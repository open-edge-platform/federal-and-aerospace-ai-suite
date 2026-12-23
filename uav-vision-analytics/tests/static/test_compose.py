# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""ST-04, ST-05: compose files are valid, bind published ports to HOST_IP, and use only variables that are defined."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from lib import repo

COMPOSE = {
    "va": ["docker-compose-pymavlink.yml"],
    "gs": ["docker-compose.yml", "docker-compose-mediamtx.yml", "docker-compose-vss.yml"],
}
CASES = [(c, f) for c, names in COMPOSE.items() for f in names]
IDS = [f"{c}:{f}" for c, f in CASES]
# The file combinations the Makefiles start: overlays only make sense together with their base file.
STACKS = [
    ("va", ["docker-compose-pymavlink.yml"]),
    ("gs", ["docker-compose.yml"]),
    ("gs", ["docker-compose.yml", "docker-compose-mediamtx.yml"]),
    ("gs", ["docker-compose.yml", "docker-compose-mediamtx.yml", "docker-compose-vss.yml"]),
]
STACK_IDS = [f"{c}:{'+'.join(f)}" for c, f in STACKS]
# Standard proxy variables and values a compose file may read without a default.
STANDARD = {"http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
# Folders a bind mount may point to before the first run: they are generated or downloaded.
GENERATED = ("configs/nginx/ssl", "resources", "configs/certs", "data")


def _path(component, name):
    return repo.COMPONENTS[component] / name


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_compose_has_services(component, name):
    services = repo.compose_services(_path(component, name))
    assert services, "no services"


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_published_ports_are_bound_to_an_address(component, name):
    """Published ports bind ${HOST_IP}/${VIZ_HOST_IP} (or loopback); a bare 'PORT:PORT' would open all interfaces."""
    unbound = [f"{svc}: {hip or '(none)'}:{hp}->{cp}/{proto}"
               for svc, hip, hp, cp, proto in repo.published_ports(_path(component, name))
               if hip in ("", "0.0.0.0")]
    assert not unbound, "published on all interfaces: " + "; ".join(unbound)


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_no_host_port_published_twice_in_one_stack(component, name):
    """Two services may share a host port only when their profiles never run together."""
    services = repo.compose_services(_path(component, name))
    seen = {}
    for svc, _ip, host_port, _cp, proto in repo.published_ports(_path(component, name)):
        seen.setdefault((host_port, proto), []).append(svc)
    clashes = []
    for key, owners in seen.items():
        if len(owners) < 2:
            continue
        profiles = [set(services[o].get("profiles") or ["<always>"]) for o in owners]
        overlap = any(profiles[i] & profiles[j] for i in range(len(owners)) for j in range(i + 1, len(owners)))
        if overlap:
            clashes.append(f"{key[0]}/{key[1]} by {owners}")
    assert not clashes, clashes


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_expose_is_not_used(component, name):
    """`expose:` publishes nothing and only confuses readers (the guides rely on nginx being the only entry)."""
    used = [svc for svc, spec in repo.compose_services(_path(component, name)).items() if "expose" in spec]
    assert not used, f"expose: in {used}"


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_images_are_pinned(component, name):
    """Every pulled image has an explicit tag or digest, and none is :latest (built images are exempt)."""
    env = repo.env_keys(repo.COMPONENTS[component] / ".env.example")
    services = repo.compose_services(_path(component, name))
    bad = []
    for svc, image in repo.compose_images(_path(component, name)).items():
        if "build" in services[svc]:
            continue
        image = repo.expand(image, env)
        tail = image.rsplit("/", 1)[-1]
        if "@sha256:" in image:
            continue
        if ":" not in tail:
            bad.append(f"{svc}: {image} has no tag")
        elif tail.endswith(":latest"):
            bad.append(f"{svc}: {image} uses latest")
    assert not bad, bad


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_bind_mount_sources_exist(component, name):
    base = _path(component, name).parent
    env = repo.env_keys(repo.COMPONENTS[component] / ".env.example")
    missing = []
    for svc, spec in repo.compose_services(_path(component, name)).items():
        for volume in spec.get("volumes") or []:
            source = volume.get("source") if isinstance(volume, dict) else repo.expand(str(volume), env).split(":")[0]
            if not source or not str(source).startswith("."):
                continue
            rel = os.path.normpath(os.path.join(base, source))
            relative = os.path.relpath(rel, repo.COMPONENTS[component])
            if os.path.exists(rel) or relative.startswith(GENERATED):
                continue
            missing.append(f"{svc}: {source}")
    assert not missing, missing


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_build_contexts_stay_inside_the_application_folder(component, name):
    """A build context in a sibling folder (the SDK) breaks `make pymav-up` as soon as that folder is not there."""
    base = _path(component, name).parent
    outside = []
    for svc, spec in repo.compose_services(_path(component, name)).items():
        build = spec.get("build")
        context = build if isinstance(build, str) else (build or {}).get("context")
        if context and not (base / context).resolve().is_relative_to(repo.COMPONENTS[component].resolve()):
            outside.append(f"{svc}: build context {context}")
    assert not outside, outside


@pytest.mark.parametrize("component,name", CASES, ids=IDS)
def test_build_contexts_exist(component, name):
    base = _path(component, name).parent
    bad = []
    for svc, spec in repo.compose_services(_path(component, name)).items():
        build = spec.get("build")
        if not build:
            continue
        context = build if isinstance(build, str) else build.get("context", ".")
        if "dockerfile_inline" in (build if isinstance(build, dict) else {}):
            continue
        folder = (base / context).resolve()
        dockerfile = build.get("dockerfile", "Dockerfile") if isinstance(build, dict) else "Dockerfile"
        if not (folder / dockerfile).is_file():
            bad.append(f"{svc}: {folder / dockerfile}")
    assert not bad, bad


@pytest.mark.parametrize("component", ["va", "gs"])
def test_variables_without_default_are_in_env_example(component):
    """A ${VAR} with no default must be set by .env or the user would get an empty value."""
    base = repo.COMPONENTS[component]
    env = repo.env_keys(base / ".env.example")
    missing = {}
    for name in COMPOSE[component]:
        path = base / name
        for var, covered in repo.compose_variables_with_default(path).items():
            if not covered and var not in env and var not in STANDARD:
                missing.setdefault(var, []).append(name)
    assert not missing, f"used without a default and not in .env.example: {missing}"


@pytest.mark.parametrize("component", ["va", "gs"])
def test_env_example_has_no_orphans(component):
    """Every setting of .env.example is read by a compose file, the Makefile, a script or the backend."""
    base = repo.COMPONENTS[component]
    keys = repo.env_keys(base / ".env.example")
    corpus = ""
    for path in repo.files(base, "*"):
        if path.name == ".env.example" or path.suffix in (".md", ".avi", ".png", ".jpg", ".svg", ".gif", ".pyc"):
            continue
        if any(part in str(path) for part in ("/docs/", "/.github/", "/skills/", "/.claude/")):
            continue
        try:
            corpus += path.read_text(encoding="utf-8") + "\n"
        except (UnicodeDecodeError, OSError):
            continue
    orphans = sorted(key for key in keys if not re.search(rf"\b{re.escape(key)}\b", corpus))
    assert not orphans, f"in .env.example but read nowhere: {orphans}"


def _compose_env(component, files):
    base = repo.COMPONENTS[component]
    env = dict(repo.env_keys(base / ".env.example"))
    if not env.get("HOST_IP"):
        env["HOST_IP"] = "127.0.0.1"
    for name in files:
        for var in repo.compose_required_vars(base / name):
            env[var] = env.get(var) or "x"
        for var, covered in repo.compose_variables_with_default(base / name).items():
            if not covered:
                env.setdefault(var, "x")
    return env


def _compose_config(component, files, extra_env):
    if not shutil.which("docker"):
        pytest.skip("docker not installed")
    base = repo.COMPONENTS[component]
    # `make` exports names such as "-*-command-variables-*-" and MAKEFLAGS; compose cannot read them from an env file
    env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "no_proxy")
           and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) and "\n" not in v and not k.startswith(("MAKE", "MFLAGS"))}
    env.update(_compose_env(component, files))
    env.update(extra_env)
    cmd = ["docker", "compose"]
    for name in files:
        cmd += ["-f", str(base / name)]
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp) / "env"
        env_file.write_text("\n".join(f"{k}={v}" for k, v in env.items()))
        result = subprocess.run(cmd[:2] + ["--env-file", str(env_file)] + cmd[2:] + ["--profile", "*", "config", "--format", "json"],
                                capture_output=True, text=True, env=env, cwd=base, timeout=60)
    assert result.returncode == 0, result.stderr.strip()[:600]
    return json.loads(result.stdout)


@pytest.mark.needs_docker
@pytest.mark.parametrize("component,files", STACKS, ids=STACK_IDS)
def test_docker_compose_config_is_valid(component, files):
    _compose_config(component, files, {})


@pytest.mark.needs_docker
@pytest.mark.parametrize("name", COMPOSE["va"])
@pytest.mark.parametrize("corporate", [False, True], ids=["no-proxy-env", "proxy-env"])
def test_no_proxy_never_starts_with_a_comma(name, corporate):
    """The DLSPS image rejects a no_proxy value that starts with a comma (seen behind a corporate proxy)."""
    extra = {"no_proxy": "localhost,10.0.0.0/8", "NO_PROXY": "localhost,10.0.0.0/8"} if corporate else {}
    config = _compose_config("va", [name], extra)
    bad = []
    for svc, spec in config["services"].items():
        for key in ("no_proxy", "NO_PROXY"):
            value = (spec.get("environment") or {}).get(key)
            if value is not None and (value.startswith(",") or ",," in value or value.endswith(",")):
                bad.append(f"{svc}.{key}={value!r}")
            if corporate and value is not None and not value.startswith("localhost"):
                bad.append(f"{svc}.{key} lost the host's no_proxy: {value!r}")
    assert not bad, bad
