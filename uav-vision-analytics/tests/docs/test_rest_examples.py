# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every `curl` example in the guides calls a route that exists and sends what the route requires."""

import re
from urllib.parse import parse_qs

import pytest

from lib import docs, repo, routes

DOCS = docs.md_files()
URL = re.compile(r"""https?://[^\s"'`\\|)]+""")
CURL_SPLIT = re.compile(r"(?=\bcurl\b)")
NOT_AN_APP = ("github", "astral", "gh.io")
METHODS = r"(?:GET|POST|PUT|PATCH|DELETE)"
ROUTE_CELL = re.compile(rf"`({METHODS}(?:/{METHODS})*)\s+(/api/[A-Za-z0-9_/.{{}}-]*[A-Za-z0-9_}}])|`(/api/[A-Za-z0-9_/.{{}}-]*[A-Za-z0-9_}}])`")


def _curls(md):
    """(fence line, method, path, query dict, command) of the first application URL of each curl command in the guide's code blocks."""
    found = []
    for fence in docs.file_fences(md):
        for chunk in CURL_SPLIT.split(fence.body)[1:]:
            command = chunk.split("\n\n")[0]
            urls = [u for u in URL.findall(command) if not any(host in u for host in NOT_AN_APP)]
            if not urls:
                continue
            method = re.search(r"(?:-X|--request)\s+([A-Z]+)", command)
            method = method.group(1) if method else ("POST" if re.search(r"\s(-d|--data\S*|-F)\s", command) else "GET")
            path, _, query = re.sub(r"^https?://[^/]+", "", urls[0]).partition("?")
            found.append((fence.line, method, path.rstrip("/.,"), parse_qs(query.rstrip("\"'")), command))
    return found


def _service(path):
    """ "dlsps" (pipeline server and metrics), "gs" (ground-station backend) or None for a path of another server."""
    if path.startswith(("/pipelines", "/api/v1/metrics", "/metrics/")):
        return "dlsps"
    if path.startswith("/api/"):
        return "gs"
    return None


@pytest.mark.parametrize("md", DOCS, ids=docs.relative)
def test_curl_examples_call_existing_routes_with_their_required_parameters(md):
    problems = []
    gs_routes = routes.gs_routes()
    for line, method, path, query, command in _curls(md):
        kind = _service(path)
        if kind is None:
            continue
        label = f"line {line}: {method} {path}"
        if kind == "dlsps":
            probe = re.sub(r"\$\{?\w+\}?|<[^>]+>|\{[^}]+\}", "X", path)
            if not any(m == method and re.fullmatch(p, probe) for m, p in routes.DLSPS_ROUTES):
                problems.append(f"{label}: not a DL Streamer Pipeline Server / metrics route")
        else:
            match = [r for r in gs_routes if r[0] == path]
            if not match:
                problems.append(f"{label}: the ground station has no such route")
                continue
            if not any(method in r[1] for r in match):
                problems.append(f"{label}: route exists but not for {method} (offers {sorted(set().union(*(r[1] for r in match)))})")
                continue
            required = set().union(*(r[2] for r in match if method in r[1]))
            given = set(query) | set(re.findall(r"[?&]([A-Za-z_]+)=", command))
            missing = sorted(required - given)
            if missing:
                problems.append(f"{label}: missing required query parameter(s) {missing} (the route answers 422 without them)")
    assert not problems, "\n".join(problems)


def test_the_guides_contain_curl_examples_for_both_services():
    kinds = {_service(path) for md in DOCS for _l, _m, path, _q, _c in _curls(md)}
    assert {"dlsps", "gs"} <= kinds, f"extraction found only {kinds}"


def _documented_gs_routes():
    """path -> methods of the backend route tables in configuration.md (`GET/POST /api/x`, and `/api/y` after it in the same cell)."""
    documented = {}
    text = repo.text(docs.GS_GUIDE / "configuration.md")
    for line in text.splitlines():
        for cell in line.split("|") if line.lstrip().startswith("|") else ():
            methods = None
            for match in ROUTE_CELL.finditer(cell):
                if match.group(1):
                    methods = set(match.group(1).split("/"))
                    documented.setdefault(match.group(2), set()).update(methods)
                elif methods:
                    documented.setdefault(match.group(3), set()).update(methods)
    return documented


def test_ground_station_route_table_matches_the_backend():
    """configuration.md lists every backend route with its methods, and no route the backend does not have."""
    documented = _documented_gs_routes()
    actual = {}
    for path, methods, _required, _all in routes.gs_routes():
        actual.setdefault(path, set()).update(methods)
    assert len(documented) >= 10, f"only {sorted(documented)} found: the table parsing broke"
    ghosts = sorted(set(documented) - set(actual))
    assert not ghosts, f"configuration.md documents routes the backend does not have: {ghosts}"
    undocumented = sorted(set(actual) - set(documented))
    assert not undocumented, f"backend routes missing from configuration.md: {undocumented}"
    methods = {path: (sorted(documented[path]), sorted(actual[path])) for path in actual if documented[path] != actual[path]}
    assert not methods, f"documented methods differ from the backend's (documented, backend): {methods}"
