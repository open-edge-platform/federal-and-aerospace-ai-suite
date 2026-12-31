# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Compose files are valid, bind published ports to HOST_IP, and use only variables that are defined."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from lib import repo

CASES = [
    pytest.param(component, repo.COMPONENTS[component] / name, id=f"{component}:{name}") for component, names in repo.COMPOSE_FILES.items() for name in names
]
# The file combinations the Makefiles start: overlays only make sense together with their base file.
STACKS = {
    "va:docker-compose-pymavlink.yml": ("va", ["docker-compose-pymavlink.yml"]),
    "gs:docker-compose.yml": ("gs", ["docker-compose.yml"]),
    "gs:docker-compose.yml+docker-compose-mediamtx.yml": ("gs", ["docker-compose.yml", "docker-compose-mediamtx.yml"]),
    "gs:docker-compose.yml+docker-compose-mediamtx.yml+docker-compose-vss.yml": (
        "gs",
        ["docker-compose.yml", "docker-compose-mediamtx.yml", "docker-compose-vss.yml"],
    ),
}
# Proxy variables a compose file may read without a default.
STANDARD = {"http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
# Folders a bind mount may point to before the first run: they are generated or downloaded.
GENERATED = ("configs/nginx/ssl", "resources", "configs/certs", "data")


def _builds(path):
    """(service, build mapping) of every service of the compose file that is built; `build: <context>` becomes {"context": ...}."""
    for svc, spec in repo.compose_services(path).items():
        build = spec.get("build")
        if build:
            yield svc, {"context": build} if isinstance(build, str) else build


@pytest.mark.parametrize("component", repo.COMPOSE_FILES)
def test_every_shipped_compose_file_is_checked(component):
    """A new compose file must be added to repo.COMPOSE_FILES (and STACKS), or none of the checks below would read it."""
    shipped = {p.name for p in repo.COMPONENTS[component].glob("docker-compose*.yml") if not repo.is_skipped(p)}
    assert shipped == set(repo.COMPOSE_FILES[component])


@pytest.mark.parametrize("component,path", CASES)
def test_compose_file_defines_services(component, path):
    assert repo.compose_services(path), "no services"


@pytest.mark.parametrize("component,path", CASES)
def test_published_ports_are_bound_to_an_address(component, path):
    """Published ports bind ${HOST_IP}/${VIZ_HOST_IP} (or loopback); a bare 'PORT:PORT' would open all interfaces."""
    unbound = [f"{svc}: {hip or '(none)'}:{hp}->{cp}/{proto}" for svc, hip, hp, cp, proto in repo.published_ports(path) if hip in ("", "0.0.0.0")]
    assert not unbound, "published on all interfaces: " + "; ".join(unbound)


@pytest.mark.parametrize("component,path", CASES)
def test_published_ports_default_to_loopback_when_no_address_is_set(component, path):
    wide = [port for port in repo.published_ports(path, {}) if port[1] != "127.0.0.1"]
    assert not wide, f"publishes beyond loopback when the host address variable is unset: {wide}"


@pytest.mark.parametrize("component,path", CASES)
def test_no_host_port_is_published_twice_by_services_that_run_together(component, path):
    """Two services may share a host port only when their profiles never run together."""
    services = repo.compose_services(path)
    owners_by_port = {}
    for svc, _ip, host_port, _cp, proto in repo.published_ports(path):
        owners_by_port.setdefault((host_port, proto), []).append(svc)
    clashes = []
    for (port, proto), owners in owners_by_port.items():
        profiles = [set(services[o].get("profiles") or ["<always>"]) for o in owners]
        if any(profiles[i] & profiles[j] for i in range(len(owners)) for j in range(i + 1, len(owners))):
            clashes.append(f"{port}/{proto} by {owners}")
    assert not clashes, clashes


@pytest.mark.parametrize("component,path", CASES)
def test_expose_is_not_used(component, path):
    """`expose:` publishes nothing and only confuses readers (the guides rely on nginx being the only entry)."""
    used = [svc for svc, spec in repo.compose_services(path).items() if "expose" in spec]
    assert not used, f"expose: in {used}"


@pytest.mark.parametrize("component,path", CASES)
def test_pulled_images_are_pinned_to_a_tag_other_than_latest(component, path):
    """Built images are exempt; a digest counts as a pin."""
    env = repo.env_example(repo.COMPONENTS[component])
    services = repo.compose_services(path)
    bad = []
    for svc, image in repo.compose_images(path).items():
        image = repo.expand(image, env)
        if "build" in services[svc] or "@sha256:" in image:
            continue
        tail = image.rsplit("/", 1)[-1]
        if ":" not in tail:
            bad.append(f"{svc}: {image} has no tag")
        elif tail.endswith(":latest"):
            bad.append(f"{svc}: {image} uses latest")
    assert not bad, bad


@pytest.mark.parametrize("component,path", CASES)
def test_bind_mount_sources_exist(component, path):
    base = repo.COMPONENTS[component]
    env = repo.env_example(base)
    missing = []
    for svc, spec in repo.compose_services(path).items():
        for volume in spec.get("volumes") or []:
            source = volume.get("source") if isinstance(volume, dict) else repo.expand(str(volume), env).split(":")[0]
            if not source or not str(source).startswith("."):
                continue
            full = os.path.normpath(os.path.join(path.parent, source))
            if not os.path.exists(full) and not os.path.relpath(full, base).startswith(GENERATED):
                missing.append(f"{svc}: {source}")
    assert not missing, missing


@pytest.mark.parametrize("component,path", CASES)
def test_build_contexts_stay_inside_the_application_folder(component, path):
    """A build context in a sibling folder (the SDK) breaks `make pymav-up` as soon as that folder is not there."""
    app = repo.COMPONENTS[component].resolve()
    outside = [
        f"{svc}: build context {build.get('context')}"
        for svc, build in _builds(path)
        if not (path.parent / build.get("context", ".")).resolve().is_relative_to(app)
    ]
    assert not outside, outside


@pytest.mark.parametrize("component,path", CASES)
def test_build_contexts_hold_their_dockerfile(component, path):
    missing = []
    for svc, build in _builds(path):
        if "dockerfile_inline" in build:
            continue
        dockerfile = (path.parent / build.get("context", ".")).resolve() / build.get("dockerfile", "Dockerfile")
        if not dockerfile.is_file():
            missing.append(f"{svc}: {dockerfile}")
    assert not missing, missing


@pytest.mark.parametrize("component", repo.COMPOSE_FILES)
def test_variables_without_default_are_in_env_example(component):
    """A ${VAR} with no default must be set by .env or the user would get an empty value."""
    base = repo.COMPONENTS[component]
    env = repo.env_example(base)
    missing = {}
    for name in repo.COMPOSE_FILES[component]:
        for var, covered in repo.compose_variables_with_default(base / name).items():
            if not covered and var not in env and var not in STANDARD:
                missing.setdefault(var, []).append(name)
    assert not missing, f"used without a default and not in .env.example: {missing}"


@pytest.mark.parametrize("component", repo.COMPOSE_FILES)
def test_every_env_example_setting_is_read_somewhere(component):
    """Every setting of .env.example is read by a compose file, the Makefile, a script or the backend."""
    base = repo.COMPONENTS[component]
    corpus = "\n".join(content for path, content in repo.code_files(base) if path.name != ".env.example")
    orphans = sorted(set(repo.env_example(base)) - set(re.findall(r"\w+", corpus)))
    assert not orphans, f"in .env.example but read nowhere: {orphans}"


def _compose_env(component, files):
    """.env.example plus a dummy value for every variable the files require or use without a default."""
    base = repo.COMPONENTS[component]
    env = dict(repo.env_example(base))
    env["HOST_IP"] = env.get("HOST_IP") or "127.0.0.1"
    for name in files:
        for var in repo.compose_required_vars(base / name):
            env[var] = env.get(var) or "x"
        for var, covered in repo.compose_variables_with_default(base / name).items():
            if not covered:
                env.setdefault(var, "x")
    return env


def _compose_config(component, files, extra_env):
    """The `docker compose config` of the files with every profile enabled, as JSON."""
    if not shutil.which("docker"):
        pytest.skip("docker not installed")
    base = repo.COMPONENTS[component]
    # `make` exports names such as "-*-command-variables-*-" and MAKEFLAGS; compose cannot read them from an env file.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.lower() not in ("http_proxy", "https_proxy", "no_proxy")
        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k)
        and "\n" not in v
        and not k.startswith(("MAKE", "MFLAGS"))
    }
    env.update(_compose_env(component, files))
    env.update(extra_env)
    file_args = [arg for name in files for arg in ("-f", str(base / name))]
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp) / "env"
        env_file.write_text("\n".join(f"{k}={v}" for k, v in env.items()))
        result = subprocess.run(
            ["docker", "compose", "--env-file", str(env_file), *file_args, "--profile", "*", "config", "--format", "json"],
            capture_output=True,
            text=True,
            env=env,
            cwd=base,
            timeout=60,
        )
    assert result.returncode == 0, result.stderr.strip()[:600]
    return json.loads(result.stdout)


@pytest.mark.needs_docker
@pytest.mark.parametrize("component,files", STACKS.values(), ids=STACKS.keys())
def test_docker_compose_config_accepts_the_stack(component, files):
    _compose_config(component, files, {})


@pytest.mark.needs_docker
@pytest.mark.parametrize("name", repo.COMPOSE_FILES["va"])
@pytest.mark.parametrize("corporate", [False, True], ids=["no-proxy-env", "proxy-env"])
def test_no_proxy_has_no_empty_entry_and_keeps_the_host_value(name, corporate):
    """The DLSPS image rejects a no_proxy value that starts with a comma (seen behind a corporate proxy)."""
    extra = {"no_proxy": "localhost,10.0.0.0/8", "NO_PROXY": "localhost,10.0.0.0/8"} if corporate else {}
    config = _compose_config("va", [name], extra)
    bad = []
    for svc, spec in config["services"].items():
        for key in ("no_proxy", "NO_PROXY"):
            value = (spec.get("environment") or {}).get(key)
            if value is None:
                continue
            if value.startswith(",") or ",," in value or value.endswith(","):
                bad.append(f"{svc}.{key}={value!r}")
            if corporate and not value.startswith("localhost"):
                bad.append(f"{svc}.{key} lost the host's no_proxy: {value!r}")
    assert not bad, bad
