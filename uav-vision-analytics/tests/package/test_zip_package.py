# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The ZIP package the guides tell a user to install: where it is published, what it holds, and that `make init` works in it.

The guides say: curl -OjL <release URL>/uav-mission-apps.zip, unzip it, cd into an application folder, run `make init`.
The package is built here from the repository with the same `make uav-mission-apps` CI uses, so a change that breaks the
package (a new top-level folder, a file left out, device state or the test suite leaking in) fails the pull request.
"""

import glob
import os
import re
import shutil
import subprocess
import time
import zipfile

import pytest

from lib import docs, repo

pytestmark = [pytest.mark.package]

ROOT = repo.ROOT
ZIP_NAME = "uav-mission-apps.zip"
APPS = ("uav-vision-analytics", "uav-ground-station")
TOP_LEVEL = {"uav-mission-compute-sdk", "uav-vision-analytics", "uav-ground-station"}
URL_RE = re.compile(r"https://github\.com/[^\s)`\"']+/releases/download/[^\s)`\"']+")
EXPECTED_URL = f"https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/releases/download/fedaero-latest/{ZIP_NAME}"
# Device state, developer files and the test suite, which must never ship.
FORBIDDEN = (
    r"(^|/)tests/",
    r"(^|/)pytest\.ini$",
    r"(^|/)conftest\.py$",
    r"(^|/)\.env$",
    r"/ssl/",
    r"/resources/venv/",
    r"/resources/models/",
    r"/resources/ov_models/",
    r"(^|/)__pycache__/",
    r"\.pyc$",
    r"(^|/)\.pytest_cache/",
    r"(^|/)\.ruff_cache/",
    r"(^|/)\.coverage$",
    r"(^|/)\.git/",
    r"/reports/",
    r"/\.model_download_logs/",
    r"/benchmark/results/",
)


def _need(tool):
    if shutil.which(tool) is None:
        pytest.skip(f"{tool} is not installed")


def _build(dist):
    out = subprocess.run(["make", "uav-mission-apps", f"DIST_DIR={dist}"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr[-1500:]
    return dist / ZIP_NAME


def _unzip(archive, target):
    _need("unzip")
    target.mkdir(parents=True, exist_ok=True)
    out = subprocess.run(["unzip", "-q", str(archive)], cwd=target, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    return target


def _make_init(app_dir):
    """`make init` as a user runs it, without a terminal to answer its questions."""
    return subprocess.run(["make", "init"], cwd=app_dir, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)


def _initialised_env(app_dir):
    """The .env of the unzipped application, running `make init` first when no earlier test did."""
    env = app_dir / ".env"
    if not env.is_file():
        out = _make_init(app_dir)
        assert out.returncode == 0, out.stdout[-800:] + out.stderr[-800:]
        assert env.is_file(), "make init did not create .env"
    return env


def _git_ls(*options):
    """`git ls-files <options>` of the packaged folders, NUL-separated; skips outside a git checkout."""
    _need("git")
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", *options, "--", *sorted(TOP_LEVEL)], capture_output=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return out.stdout.decode()


@pytest.fixture(scope="session")
def built_zip(tmp_path_factory):
    """The package, built once per run into a folder that does not exist yet."""
    _need("make"), _need("zip")
    if not (ROOT / "Makefile").is_file():
        pytest.skip("no top-level Makefile (not a repository checkout)")
    zip_path = _build(tmp_path_factory.mktemp("dist") / "nested" / "dist")
    assert zip_path.is_file(), f"make did not produce {zip_path}"
    return zip_path


@pytest.fixture(scope="session")
def names(built_zip):
    with zipfile.ZipFile(built_zip) as z:
        return z.namelist()


@pytest.fixture(scope="session")
def unzipped(built_zip, tmp_path_factory):
    return _unzip(built_zip, tmp_path_factory.mktemp("user home") / "install dir")  # spaces in the path on purpose


# --- the documented download -------------------------------------------------------------------------------------


def test_the_guides_point_at_the_published_package():
    urls = {url.rstrip(".,;") for md in docs.md_files() for url in URL_RE.findall(repo.text(md))}
    assert urls, "no guide shows how to download the package"
    assert urls == {EXPECTED_URL}, f"unexpected package URLs in the guides: {sorted(urls - {EXPECTED_URL})}"


def test_the_published_name_is_what_the_makefile_builds(built_zip):
    assert built_zip.name == EXPECTED_URL.rsplit("/", 1)[1]


# A proxy or the release storage answers 5xx now and then; curl retries those (not a 404) with these settings.
DOWNLOAD_ATTEMPTS = 5
RETRY_DELAY = 5


def _curl_first_bytes(url, count=4):
    """(HTTP status, first bytes) of a GET with a byte range. curl, like the guides, so the proxy and CA settings of the
    reader's machine apply; GET, not HEAD: GitHub redirects to a signed storage URL that only accepts GET."""
    _need("curl")
    out = subprocess.run(
        [
            "curl",
            "-sL",
            "-r",
            f"0-{count - 1}",
            "-o",
            "-",
            "-w",
            "\n%{http_code}",
            "--retry",
            str(DOWNLOAD_ATTEMPTS),
            "--retry-delay",
            str(RETRY_DELAY),
            "-m",
            "90",
            url,
        ],
        capture_output=True,
        timeout=600,
    )
    body, _, status = out.stdout.rpartition(b"\n")
    return int(status or 0), body


@pytest.mark.needs_network
def test_the_download_url_is_reachable():
    status, first = _curl_first_bytes(EXPECTED_URL)
    assert status in (200, 206), f"{EXPECTED_URL} -> HTTP {status}"
    assert first[:2] == b"PK", "the download is not a ZIP file"


@pytest.mark.needs_network
def test_a_wrong_release_name_is_not_found():
    """Negative: the check above is real, not a URL that answers 200 for anything."""
    status, _ = _curl_first_bytes(EXPECTED_URL.replace("fedaero-latest", "no-such-release-tag"))
    assert status == 404


GUIDES_WITH_DOWNLOAD = (
    "uav-vision-analytics/docs/user-guide/uav-vision-analytics/deploy/deploy-standalone.md",
    "uav-vision-analytics/docs/user-guide/uav-ground-station/get-started.md",
)
# Files the guides tell a user to open or run after unzipping.
PACKAGED = (
    *(f"{app}/{name}" for app in APPS for name in ("Makefile", ".env.example", "README.md")),
    *GUIDES_WITH_DOWNLOAD,
    *(f"uav-ground-station/{name}" for name in repo.COMPOSE_FILES["gs"]),
    "uav-ground-station/backend/main.py",
    "uav-ground-station/configs/mediamtx.yml",
    *(f"uav-vision-analytics/{name}" for name in repo.COMPOSE_FILES["va"]),
    "uav-vision-analytics/configs/cameras-pymavlink.yaml",
    "uav-vision-analytics/scripts/mavlink_pipeline_manager.py",
)


def _documented_install_commands(guide):
    """The shell lines of the guide's 'Download the ZIP' block, exactly as a reader copies them."""
    for fence in docs.file_fences(ROOT / guide):
        commands = docs.commands(fence.body)
        if any(c.startswith("curl -OjL") for c in commands):
            return commands
    return []


@pytest.mark.parametrize("guide", GUIDES_WITH_DOWNLOAD)
def test_the_guide_documents_the_download_and_the_unzip(guide):
    commands = _documented_install_commands(guide)
    assert commands and commands[0] == f"curl -OjL {EXPECTED_URL}", commands
    assert any(f"unzip {ZIP_NAME}" in fence.body for fence in docs.file_fences(ROOT / guide))


@pytest.fixture(scope="session")
def run_download(tmp_path_factory):
    """Runs a documented download command in an empty folder and unzips the result; each distinct command runs once."""
    done = {}

    def run(command):
        if command not in done:
            _need("curl"), _need("unzip")
            folder = tmp_path_factory.mktemp("download")
            target = folder / ZIP_NAME
            # curl -OjL (as the guides write it) exits 0 on an HTTP error page too: retry until the body is the package.
            for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
                target.unlink(missing_ok=True)
                result = subprocess.run(command, shell=True, cwd=folder, capture_output=True, text=True, timeout=600)
                if result.returncode == 0 and zipfile.is_zipfile(target):
                    break
                time.sleep(RETRY_DELAY * attempt)
            assert result.returncode == 0, f"{command}: {result.stderr[-500:]}"
            assert zipfile.is_zipfile(target), f"{command} did not download a ZIP ({target.stat().st_size if target.exists() else 0} bytes)"
            assert target.stat().st_size > 1_000_000, "the downloaded file is too small to be the package"
            done[command] = _unzip(folder / ZIP_NAME, folder)
        return done[command]

    return run


@pytest.mark.needs_network
@pytest.mark.parametrize("guide", GUIDES_WITH_DOWNLOAD)
def test_the_documented_download_and_unzip_give_both_application_folders(guide, run_download):
    """Runs the commands of the guide as written (curl -OjL, unzip) in an empty folder, with the network the reader has."""
    folder = run_download(_documented_install_commands(guide)[0])
    for app in APPS:
        assert (folder / app / "Makefile").is_file(), f"{app}/ is not in the downloaded package"


# --- what the package holds --------------------------------------------------------------------------------------


def test_the_package_is_a_valid_zip(built_zip):
    with zipfile.ZipFile(built_zip) as z:
        assert z.testzip() is None


def test_the_package_holds_only_the_three_product_folders(names):
    assert {n.split("/", 1)[0] for n in names} == TOP_LEVEL


@pytest.mark.parametrize("app", APPS)
def test_each_application_folder_is_there_and_not_empty(names, app):
    assert sum(n.startswith(app + "/") and not n.endswith("/") for n in names) > 20


@pytest.mark.parametrize("entry", PACKAGED)
def test_a_file_the_guides_rely_on_is_in_the_package(names, entry):
    assert entry in names


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_no_device_state_developer_file_or_test_file_in_the_package(names, pattern):
    leaked = [n for n in names if re.search(pattern, n)]
    assert not leaked, f"{pattern!r} must not ship: {leaked[:5]}"


def test_every_tracked_file_that_may_ship_is_in_the_package(names):
    forbidden = re.compile("|".join(FORBIDDEN))
    tracked = {n for n in _git_ls("-z").split("\0") if n and not (ROOT / n).is_symlink() and not forbidden.search(n)}
    missing = sorted(tracked - set(names))
    assert not missing, f"tracked files missing from the package: {missing[:10]}"


def test_a_stale_package_is_replaced_not_updated(built_zip, names, tmp_path):
    """An older package in dist/ (a re-run) is rebuilt from scratch; `zip` alone would keep its stale entries."""
    stale = tmp_path / ZIP_NAME
    shutil.copy(built_zip, stale)
    with zipfile.ZipFile(stale, "a") as z:
        z.writestr("uav-vision-analytics/stale-file-from-an-old-build.txt", "old")
    os.utime(stale, (0, 0))
    rebuilt = _build(tmp_path)
    assert sorted(zipfile.ZipFile(rebuilt).namelist()) == sorted(names)


def test_no_git_ignored_file_of_the_checkout_is_in_the_package(names):
    """Device state of a deployed checkout (.env, TLS keys, models, venv, caches, results) is git-ignored and never ships."""
    ignored = {n for n in _git_ls("-z", "-o", "-i", "--exclude-standard").split("\0") if n}
    leaked = sorted(ignored & set(names))
    assert not leaked, f"git-ignored files in the package: {leaked[:10]}"


def test_executable_scripts_stay_executable_in_the_package(built_zip):
    """make init and make pymav-up run ./scripts/*.sh directly: a lost exec bit breaks them after unzip."""
    executable = {line.split("\t", 1)[1] for line in _git_ls("-s").splitlines() if line.startswith("100755 ")}
    with zipfile.ZipFile(built_zip) as z:
        modes = {i.filename: (i.external_attr >> 16) & 0o777 for i in z.infolist()}
    lost = sorted(n for n in executable if n in modes and not modes[n] & 0o100)
    assert executable & set(modes) and not lost, f"no exec bit in the package: {lost[:10]}"


# --- unzip and `make init`, as the guides tell a user -----------------------------------------------------------


@pytest.mark.parametrize("app", APPS)
def test_unzip_extracts_the_application_folder(unzipped, app):
    assert (unzipped / app / "Makefile").is_file()


@pytest.mark.parametrize(
    "app,target",
    [
        ("uav-vision-analytics", "init"),
        ("uav-vision-analytics", "pymav-up"),
        ("uav-vision-analytics", "model"),
        ("uav-ground-station", "init"),
        ("uav-ground-station", "up"),
    ],
)
def test_documented_make_target_expands_in_the_unzipped_tree(unzipped, app, target):
    """`make -n` parses the Makefile and its includes without running anything."""
    out = subprocess.run(["make", "-n", target], cwd=unzipped / app, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-500:]


@pytest.mark.parametrize("app,key", [("uav-vision-analytics", "HOST_IP"), ("uav-ground-station", "VIZ_HOST_IP")])
def test_make_init_creates_an_env_file_with_every_setting_and_a_host_address(unzipped, app, key):
    _need("make")
    app_dir = unzipped / app
    (app_dir / ".env").unlink(missing_ok=True)
    values = repo.env_keys(_initialised_env(app_dir))
    assert re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", values.get(key, "")), f"{key} is not an IPv4 address: {values.get(key)!r}"
    missing = sorted(set(repo.env_example(app_dir)) - set(values))
    assert not missing, f"keys of .env.example missing from .env: {missing[:5]}"


@pytest.mark.parametrize("app", APPS)
def test_make_init_keeps_an_existing_env(unzipped, app):
    """Running it again (or after the user edited .env) must not overwrite the user's settings."""
    env = _initialised_env(unzipped / app)
    env.write_text(env.read_text() + "\nUSER_MARKER=keep-me\n")
    out = _make_init(unzipped / app)
    assert out.returncode == 0, out.stderr[-500:]
    assert "USER_MARKER=keep-me" in env.read_text()


# device variable -> (globs of the host nodes that must all exist, prefix of the mapped node)
DEVICE_NODES = {
    "GPU_DEVICE": (("/dev/dri/card*", "/dev/dri/renderD*"), "/dev/dri/card"),
    "GPU_RENDER_DEVICE": (("/dev/dri/card*", "/dev/dri/renderD*"), "/dev/dri/renderD"),
    "NPU_DEVICE": (("/dev/accel/accel*",), "/dev/accel/accel"),
}


@pytest.mark.parametrize("key", DEVICE_NODES)
@pytest.mark.parametrize("app", APPS)
def test_make_init_maps_exactly_the_devices_the_host_has(unzipped, app, key):
    """A GPU or NPU node of the host is mapped; a host without one gets /dev/null, so compose starts on a CPU-only host."""
    value = repo.env_keys(_initialised_env(unzipped / app)).get(key, "")
    globs, prefix = DEVICE_NODES[key]
    if all(glob.glob(g) for g in globs):
        assert value.startswith(prefix) and os.path.exists(value), f"{key}={value!r} although the host has {prefix}*"
    else:
        assert value == "/dev/null", f"{key}={value!r} on a host without {prefix}*"


def test_the_build_contexts_of_the_unzipped_compose_files_exist(unzipped):
    """The package needs nothing from the repository around it to build its images."""
    problems = []
    for app in APPS:
        for compose in (unzipped / app).glob("docker-compose*.yml"):
            for name, svc in repo.compose_services(compose).items():
                build = svc.get("build")
                context = build if isinstance(build, str) else (build or {}).get("context")
                if context and not (compose.parent / context).resolve().exists():
                    problems.append(f"{app}/{compose.name}:{name} build context {context}")
    assert not problems, problems
