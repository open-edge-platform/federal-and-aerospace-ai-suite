# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The dashboard files, the API calls they make, and the settings the backend reads."""

import re
import shutil
import subprocess

import pytest

from lib import gs, repo

STATIC = repo.GS / "backend" / "static"
JS_FILES = sorted(p for p in (STATIC / "js").rglob("*.js") if "vendor" not in p.relative_to(STATIC).parts)
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
# src="js/app.js?v=59": the path, without the cache-busting query string
PAGE_REFS = re.findall(r'(?:src|href)="/?([^"#:?]+\.(?:js|css|svg|png|ico))(?:\?[^"]*)?"', INDEX)
COMPOSE_FILES = ("docker-compose.yml", "docker-compose-vss.yml", "docker-compose-mediamtx.yml")
GUIDES = repo.VA / "docs/user-guide"


def _compose_text():
    return "".join((repo.GS / name).read_text(encoding="utf-8") for name in COMPOSE_FILES)


# ── served files ──────────────────────────────────────────────────────────────


def test_the_dashboard_is_served_and_revalidated_on_every_load(client):
    response = client.get("/")
    assert response.status_code == 200 and "text/html" in response.headers["content-type"]
    assert response.headers["cache-control"] == "no-cache", "a rebuilt image must never be paired with stale assets"


@pytest.mark.parametrize("path", ["/js/app.js", "/js/search.js", "/js/summary.js", "/js/arch.js", "/js/utils/charts.js", "/css/styles.css"])
def test_assets_are_served_and_revalidated(client, path):
    response = client.get(path)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache" and len(response.content) > 100


def test_api_responses_are_not_given_the_static_cache_header(client):
    assert client.get("/api/sessions").headers.get("cache-control") != "no-cache"


@pytest.mark.parametrize("path", ["/nope.html", "/main.py", "/../main.py", "/%2e%2e/main.py", "/css/..%2f..%2fmain.py", "/static/index.html"])
def test_unknown_paths_and_the_backend_source_are_404(client, path):
    assert client.get(path).status_code == 404


def test_every_script_and_stylesheet_the_page_loads_exists():
    assert "css/styles.css" in PAGE_REFS and "js/app.js" in PAGE_REFS, PAGE_REFS
    missing = [ref for ref in PAGE_REFS if not ref.startswith("js/vendor/") and not (STATIC / ref).is_file()]  # vendor/: fetched at image build time
    assert not missing, f"index.html loads files that do not exist: {missing}"


def test_every_script_is_loaded_by_the_page():
    unused = [js.relative_to(STATIC).as_posix() for js in JS_FILES if js.relative_to(STATIC).as_posix() not in PAGE_REFS]
    assert not unused, f"scripts that index.html never loads: {unused}"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
@pytest.mark.parametrize("js", JS_FILES, ids=[p.name for p in JS_FILES])
def test_scripts_have_valid_syntax(js):
    result = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[:400]


# ── the browser and the backend agree ─────────────────────────────────────────


def _api_calls():
    calls = set()
    for js in JS_FILES:
        text = js.read_text(encoding="utf-8")
        for match in re.finditer(r"""["'`](/api/[A-Za-z0-9_/.-]+)""", text):
            calls.add((match.group(1).rstrip("/"), js.name))
    return sorted(calls)


API_CALLS = _api_calls()


@pytest.mark.parametrize("path,source", API_CALLS, ids=[f"{p}@{s}" for p, s in API_CALLS])
def test_every_api_call_of_the_dashboard_exists_in_the_backend(path, source):
    known = {route[0] for route in gs.routes()}
    assert path in known or any(k.startswith(path + "/") for k in known) or path.rstrip("-") in known, (
        f"{source} calls {path}, which the backend does not serve"
    )


def test_the_dashboard_makes_api_calls():
    assert len(API_CALLS) >= 8


def test_every_element_id_a_script_looks_up_exists_in_the_page_or_is_created_by_a_script():
    page_ids = set(re.findall(r'\bid="([^"]+)"', INDEX))
    scripts = "\n".join(js.read_text(encoding="utf-8") for js in JS_FILES)
    created = set(re.findall(r"""\bid\s*=\s*["'`]([A-Za-z0-9_-]+)["'`]""", scripts)) | set(re.findall(r"""\.id\s*=\s*["'`]([A-Za-z0-9_-]+)""", scripts))
    looked_up = set(re.findall(r"""getElementById\(\s*["']([A-Za-z0-9_-]+)["']\s*\)""", scripts))
    assert len(looked_up) > 10, "the lookup pattern matches (almost) nothing in the scripts"
    missing = sorted(i for i in looked_up if i not in page_ids and i not in created and not re.search(rf"""id=["'`][^"'`]*{re.escape(i)}""", scripts))
    assert not missing, f"scripts look up ids that exist nowhere: {missing}"


def test_the_architecture_diagram_script_lists_the_services_the_compose_files_start():
    arch = (STATIC / "js" / "arch.js").read_text(encoding="utf-8").lower()
    for word in ("mediamtx", "metrics", "vss"):
        assert word in arch, f"arch.js never mentions {word}"


# ── settings ──────────────────────────────────────────────────────────────────


def _backend_variables():
    found = {}
    for path in sorted((repo.GS / "backend").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for name in re.findall(r"""os\.environ(?:\.get)?\(\s*["']([A-Z][A-Z0-9_]+)["']""", text) + re.findall(
            r"""os\.getenv\(\s*["']([A-Z][A-Z0-9_]+)["']""", text
        ):
            found.setdefault(name, path.name)
    return found


def test_every_setting_the_backend_reads_can_be_set_through_compose():
    """A variable the backend reads but no compose file passes in cannot be changed from .env."""
    compose = _compose_text()
    internal = {"LOG_LEVEL", "VSS_PREVIEW_CACHE_DIR", "LOCAL_METRICS_MANAGER_BASE"}  # debugging and container-internal addresses
    missing = sorted(f"{name} ({module})" for name, module in _backend_variables().items() if not re.search(rf"\b{name}\b", compose) and name not in internal)
    assert not missing, f"read by the backend, passed by no compose file: {missing}"


def test_every_setting_in_the_guide_table_is_a_variable_of_the_env_file():
    text = (GUIDES / "uav-ground-station/configuration.md").read_text(encoding="utf-8")
    env = repo.env_keys(repo.GS / ".env.example")
    listed = set(re.findall(r"`((?:VIZ|VSS|MEDIAMTX|CAPTION|DATAPREP)_[A-Z0-9_]+)`", text))
    compose = _compose_text()
    unknown = sorted(v for v in listed if v not in env and not re.search(rf"\b{v}\b", compose))
    assert not unknown, f"configuration.md documents variables that exist nowhere: {unknown}"


def test_every_setting_of_the_env_file_is_in_the_guide():
    guides = (
        "uav-ground-station/configuration.md",
        "uav-vision-analytics/how-to-customize/search-tuning/vss-search-tuning.md",
        "uav-ground-station/get-started.md",
    )
    text = "".join((GUIDES / guide).read_text(encoding="utf-8") for guide in guides)
    secrets = {"VSS_MINIO_USER", "VSS_MINIO_PASSWORD", "VSS_POSTGRES_USER", "VSS_POSTGRES_PASSWORD"}
    undocumented = sorted(k for k in repo.env_keys(repo.GS / ".env.example") if k not in text and k not in secrets)
    assert not undocumented, f"in .env.example but in no guide: {undocumented}"


def test_backend_defaults_equal_the_env_example():
    """The value used when a variable is unset must be the one .env.example shows."""
    env = repo.env_keys(repo.GS / ".env.example")
    compose = (repo.GS / "docker-compose.yml").read_text(encoding="utf-8")
    bad = []
    for key, value in env.items():
        match = re.search(rf"\${{{key}:-([^}}]*)}}", compose)
        if match and value != "" and match.group(1) != value:
            bad.append(f"{key}: .env.example={value!r} compose default={match.group(1)!r}")
    assert not bad, bad
