# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""MCP tools for the ground station: the connected UAVs and cameras, and the Flight Summary.

Both tools call the dashboard backend (`/api/sessions`, `/api/detect-pipelines`, `/api/summary`), so an agent
sees what the dashboard sees. Runs in the VSS MCP image, which already has fastmcp and httpx; see
docker-compose-hermes.yml.
"""

import os

import httpx
from fastmcp import FastMCP

BACKEND = os.environ.get("VIZ_BACKEND_URL", "http://viz-backend:8080")
MAX_WINDOW_MINUTES = 1440
mcp = FastMCP("uav")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=BACKEND, timeout=65, trust_env=False)


def _unavailable(exc: Exception) -> dict:
    return {"error": f"The ground station backend did not answer ({type(exc).__name__}). Try again shortly."}


@mcp.tool
async def uav_list_cameras() -> dict:
    """List the UAVs connected in the ground-station dashboard and the cameras each one serves.

    Returns `uavs`: one entry per connected UAV with its `host`, whether it is `reachable`, and its
    `cameras`. Each camera has `camera` (the short name other tools take), `state`, and `captioning`.
    Only a camera with `captioning: true` produces scene captions, so only it can be summarized with
    `uav_flight_summary`; a camera with `captioning: false` only runs detection. An empty `uavs` list
    means no UAV is connected in the dashboard.
    """
    uavs = []
    try:
        async with _client() as client:
            sessions = (await client.get("/api/sessions")).json().get("sessions", [])
            for session in sessions:
                resp = await client.get("/api/detect-pipelines", params={"host": session["host"]})
                resp.raise_for_status()
                found = resp.json()
                uavs.append(
                    {
                        "host": session["host"],
                        "reachable": bool(found.get("reachable")),
                        "cameras": [
                            {"camera": c["camera"], "state": c.get("state"), "captioning": bool(c.get("captioning"))}
                            for c in found.get("cameras", [])
                        ],
                    }
                )
    except (httpx.HTTPError, ValueError) as exc:
        return _unavailable(exc)
    result: dict = {"uavs": uavs}
    if not uavs:
        result["note"] = "No UAV is connected in the dashboard."
    return result


@mcp.tool
async def uav_flight_summary(host: str, cameras: list[str], window_minutes: int, max_highlights: int = 10) -> dict:
    """Summarize what one UAV's cameras described over the last `window_minutes` (required, 1-1440).

    Built from the live scene captions, not from a VSS video summary. Take `host` and the short camera
    names from `uav_list_cameras`. Returns `overview`, `highlights_by_camera` (chronological), `keywords`,
    `since` (the window start) and `covered_from` (the earliest highlight): captions are kept in a bounded
    buffer, so on a long window `covered_from` can be later than `since`. `total_captions` 0 means no
    captions were collected: the UAV is not connected, the name is wrong, or the camera is not captioning.
    """
    # A VSS stream name is `<prefix>--<camera>`; the dashboard only knows the camera part.
    names = [c.rsplit("--", 1)[-1] for c in cameras]
    window = max(1, min(window_minutes, MAX_WINDOW_MINUTES))
    body = {"host": host, "cameras": names, "window_minutes": window, "max_highlights": max_highlights}
    try:
        async with _client() as client:
            resp = await client.post("/api/summary", json=body)
    except httpx.HTTPError as exc:
        return _unavailable(exc)
    if resp.status_code == 400:
        return {"error": resp.json().get("detail", "Invalid summary request.")}
    try:
        resp.raise_for_status()
        result = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        return _unavailable(exc)
    # `highlights` repeats `highlights_by_camera`; sending both doubles what the model must read.
    if "highlights_by_camera" in result:
        result.pop("highlights", None)
    result.pop("search_context", None)
    starts = [h["start"] for cam in result.get("highlights_by_camera", []) for h in cam.get("highlights", [])]
    if starts:
        result["covered_from"] = min(starts)
    if not result.get("total_captions"):
        result["note"] = f"No captions for host {host}, cameras {names}, last {window} min."
    return result


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8000, path="/mcp", stateless_http=True)
