# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Natural-language search through the VSS stack (against a fake VSS)."""

import asyncio
import os
import time
from types import SimpleNamespace

import httpx
import pytest

from lib import fakes, gs

gs.load()
from fastapi import HTTPException  # noqa: E402

import uav_naming  # noqa: E402
import vss_search  # noqa: E402

HOST = "10.0.0.5"
OTHER = "10.0.0.6"
EPOCH = 1_800_000_000
HOST_FRONT = uav_naming.stream_name(HOST, "front")


def route_clients_to(monkeypatch, base_url=None, transport=None):
    """Every VSS client the backend opens (manager or object store) talks to `base_url` or `transport`."""

    def factory(*_args, timeout=10.0, **_kwargs):
        return httpx.AsyncClient(base_url=base_url or "http://vss", transport=transport, timeout=timeout, trust_env=False)

    monkeypatch.setattr(vss_search, "_client", factory)


@pytest.fixture(scope="module")
def _vss_server():
    server = fakes.FakeServer().start()
    yield server
    server.stop()


@pytest.fixture
def vss(_vss_server, monkeypatch):
    """A fake VSS manager answering every search query with `vss.hits`; no videos, no streams."""
    server = _vss_server
    server.routes.clear()
    server.requests.clear()
    server.hits = []
    server.add("POST", r"/search/query", lambda *_: (200, {"results": [{"query_id": "q", "results": server.hits}]}))
    server.add("GET", r"/videos", (200, {"videos": []}))
    server.add("GET", r"/streams", (200, {"streams": []}))
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(vss_search, "_prewarm_previews", lambda results: None)
    route_clients_to(monkeypatch, server.url)
    return server


@pytest.fixture
def vss_down(monkeypatch, refused_url):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    route_clients_to(monkeypatch, refused_url)


def register_cameras(*pairs):
    for host, camera in pairs:
        uav_naming.register(uav_naming.stream_name(host, camera), host, camera)


def set_peak_filters(monkeypatch, minimum, relative=0.0):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", minimum)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_RELATIVE_CUTOFF", relative)


def queried_tags(server):
    return [body.get("tags") for method, _path, _query, body in server.requests if method == "POST"]


def hit(video_id="v1", score=0.9, peak=0.5, camera=None, host=HOST, live=True, label=None, start=0, **meta):
    stream = uav_naming.stream_name(host, camera) if camera else None
    if camera:
        uav_naming.register(stream, host, camera)
    metadata = {
        "video_id": video_id,
        "relevance_score": score,
        "segment_start": start,
        "segment_end": start + 5,
        "seek_timestamp": start + 1,
        "score_breakdown": {"max_frame_score": peak},
        "bucket_name": "video-summary",
        **({"sensor_id": stream, "is_live": True} if live and stream else {}),
        **meta,
    }
    best = {"timestamp": start + 1, "media_path": f"segments/{EPOCH}.mp4", "is_live": live}
    if label:
        best["detected_label"] = label
    metadata["best_frame_info"] = best
    return {"metadata": metadata}


def search(client, query="red car", **extra):
    return client.post("/api/search", json={"query": query, **extra})


# ── switched off ──────────────────────────────────────────────────────────────


def test_search_is_off_unless_enabled(client, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_ENABLED", False)
    assert client.get("/api/search/status").json() == {"enabled": False, "reachable": False, "search_enabled": False}
    assert search(client).status_code == 404
    assert client.get("/api/search/sources").status_code == 404
    assert client.get("/api/search-video", params={"path": "bucket/x.mp4"}).status_code == 404
    assert client.get("/api/search-frame", params={"video_id": "v", "timestamp": 1}).status_code == 404


# ── status ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("feature,enabled", [("FEATURE_ON", True), ("FEATURE_OFF", False)])
def test_status_reports_reachability_and_the_search_feature(client, vss, feature, enabled):
    vss.add("GET", r"/health", (200, {}))
    vss.add("GET", r"/app/features", (200, {"search": feature}))
    data = client.get("/api/search/status").json()
    assert data["enabled"] is True and data["reachable"] is True and data["search_enabled"] is enabled
    assert set(data["playback"]) == {"preview_available", "default", "preview_height"} and "error" not in data


def test_an_unhealthy_vss_is_not_reachable_and_its_features_are_not_asked(client, vss):
    vss.add("GET", r"/health", (503, {}))
    data = client.get("/api/search/status").json()
    assert data["reachable"] is False and data["search_enabled"] is False
    assert [path for _m, path, *_ in vss.requests] == ["/health"]


def test_status_reports_the_vss_devices_shortened(client, vss, monkeypatch):
    monkeypatch.setenv("VSS_QUERY_EMBEDDING_DEVICE", "GPU.0-very-long-name")
    monkeypatch.delenv("VSS_INGEST_EMBEDDING_DEVICE", raising=False)
    monkeypatch.delenv("VSS_DETECTION_DEVICE", raising=False)
    assert client.get("/api/search/status").json()["devices"] == {"query_embedding": "GPU.0-ve"}


def test_status_when_vss_is_down(client, vss_down):
    data = client.get("/api/search/status").json()
    assert data["reachable"] is False and data["error"] == "VSS is not reachable"


def test_sources_lists_every_uav_with_its_cameras(client, vss):
    register_cameras((OTHER, "rear"), (HOST, "front"), (HOST, "back"))
    assert client.get("/api/search/sources").json() == {"hosts": [{"host": HOST, "cameras": ["back", "front"]}, {"host": OTHER, "cameras": ["rear"]}]}


# ── request validation ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"query": ""},
        {"query": "x" * 501},
        {"query": "a", "timeFilter": {"value": 0, "unit": "hours"}},
        {"query": "a", "timeFilter": {"value": 1, "unit": "years"}},
        {"query": "a", "timeFilter": {"value": 10001, "unit": "days"}},
        {"query": "a", "host": "a b"},
        {"query": "a", "host": ""},
        {"query": "a", "host": "a\n"},
        {"query": "a", "camera": ""},
        {"query": "a", "camera": "x" * 129},
        {"query": "a", "tags": "x" * 501},
    ],
)
def test_search_rejects_bad_requests(client, vss, body):
    assert client.post("/api/search", json=body).status_code == 422
    assert vss.requests == []


def test_a_blank_query_is_a_400(client, vss):
    assert search(client, "   ").status_code == 400 and vss.requests == []


@pytest.mark.parametrize("unit", vss_search.TIME_UNITS)
def test_time_filters_are_passed_on(client, vss, unit):
    search(client, "  car ", timeFilter={"value": 3, "unit": unit})
    assert vss.requests[0][3] == {"query": "car", "timeFilter": {"value": 3, "unit": unit}}


# ── which queries are sent to VSS ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "request_fields,known,expected",
    [
        ({"tags": " special "}, [(HOST, "a")], ["special"]),
        ({"host": HOST, "camera": "a"}, [], [None, HOST]),
        ({"camera": "a"}, [], [None, "a"]),
        ({}, [], [None]),
        ({}, [(HOST, "b"), (HOST, "a")], [None, "a", "b"]),
        ({}, [(OTHER, "a"), (HOST, "a")], [None, HOST, OTHER, *sorted([uav_naming.stream_name(HOST, "a"), uav_naming.stream_name(OTHER, "a")])]),
    ],
    ids=["explicit-tag", "host-scope", "camera-scope", "nothing-known", "one-uav", "two-uavs"],
)
def test_each_uav_and_camera_is_asked_for_its_own_best_matches(request_fields, known, expected):
    """VSS returns its top matches across all streams; per-scope queries keep one UAV or camera from filling the list."""
    register_cameras(*known)
    assert vss_search._tag_scopes(vss_search.SearchRequest(query="q", **request_fields)) == expected


def test_every_scope_is_one_query_and_the_same_segment_appears_once(client, vss):
    register_cameras((HOST, "a"), (OTHER, "a"))
    vss.hits = [hit(camera="a")]
    assert len(search(client).json()["results"]) == 1
    assert queried_tags(vss) == vss_search._tag_scopes(vss_search.SearchRequest(query="q"))


# ── results ───────────────────────────────────────────────────────────────────


def test_a_live_hit_is_described_with_its_uav_camera_time_and_urls(client, vss):
    vss.hits = [hit(camera="front", label="Car")]
    body = search(client, "car").json()
    result = body["results"][0]
    assert result["source"] == "live" and (result["camera"], result["host"]) == ("front", HOST)
    assert result["captured_at"] == "2027-01-15T08:00:01+00:00" and result["detected_label"] == "car"
    assert result["thumbnail_url"] == "/api/search-frame?video_id=v1&timestamp=1.0&bucket_name=video-summary&media_path=segments%2F1800000000.mp4"
    assert result["video_proxy_url"] == "/api/search-video?path=video-summary/v1/source.mp4"
    assert (result["segment_start"], result["segment_end"], result["seek_timestamp"]) == (0.0, 5.0, 1.0)
    assert body["query"] == "car" and body["total_matches"] == 1 and body["filtered_out"] == 0 and body["max_results"] == vss_search.VSS_MAX_RESULTS


def test_an_uploaded_video_has_no_uav(client, vss):
    vss.hits = [hit(video_id="u1", camera=None, live=False)]
    vss.add(
        "GET",
        r"/videos",
        (200, {"videos": [{"videoId": "u1", "name": "clip.mp4", "dataStore": {"fileName": "clip.mp4", "bucket": "b"}, "url": "u1/clip.mp4"}]}),
        first=True,
    )
    result = search(client).json()["results"][0]
    assert result["source"] == "upload" and result["camera"] is None and result["host"] is None and result["filename"] == "clip.mp4"


def test_a_hit_of_a_currently_registered_stream_is_live_even_without_live_metadata(client, vss):
    vss.hits = [hit(video_id="s1", camera=None, live=False)]
    vss.add("GET", r"/streams", (200, {"streams": [{"stream_id": "s1", "stream_name": "uav-legacy-cam"}]}), first=True)
    result = search(client).json()["results"][0]
    assert result["source"] == "live" and result["stream_name"] == "uav-legacy-cam" and result["camera"] == "uav-legacy-cam"


@pytest.mark.parametrize("route", ["/videos", "/streams"])
@pytest.mark.parametrize("reply", [(500, b"oops"), (200, ["not", "an", "object"])], ids=["error", "not-an-object"])
def test_a_failing_or_malformed_video_or_stream_list_does_not_fail_the_search(client, vss, route, reply):
    vss.add("GET", route, reply, first=True)
    vss.hits = [hit(camera="front")]
    response = search(client)
    assert response.status_code == 200 and len(response.json()["results"]) == 1


def test_hits_without_metadata_are_skipped(client, vss):
    vss.hits = [{"nometa": 1}, {"metadata": "x"}, "junk", hit(camera="front")]
    assert len(search(client).json()["results"]) == 1


@pytest.mark.parametrize(
    "scope,kept",
    [
        ({"host": HOST}, {"mine", "other-camera", "upload"}),
        ({"camera": "front"}, {"mine", "other-uav", "upload"}),
        ({"host": HOST, "camera": "front"}, {"mine", "upload"}),
    ],
    ids=["uav", "camera", "uav-and-camera"],
)
def test_scoping_a_search_keeps_the_matching_clips_and_every_upload(client, vss, scope, kept):
    vss.hits = [
        hit("mine", camera="front", host=HOST),
        hit("other-uav", camera="front", host=OTHER, start=10),
        hit("other-camera", camera="back", host=HOST, start=20),
        hit("upload", camera=None, live=False, start=30),
    ]
    assert {r["video_id"] for r in search(client, **scope).json()["results"]} == kept


def test_weak_matches_are_filtered_by_peak_score(client, vss, monkeypatch):
    set_peak_filters(monkeypatch, 0.3)
    vss.hits = [hit("strong", peak=0.5, camera="front"), hit("weak", peak=0.1, camera="front", start=10)]
    body = search(client).json()
    assert [r["video_id"] for r in body["results"]] == ["strong"] and body["filtered_out"] == 1 and body["total_matches"] == 2


def test_matches_far_below_the_best_of_the_same_camera_are_dropped(client, vss, monkeypatch):
    set_peak_filters(monkeypatch, 0.0, 0.9)
    vss.hits = [
        hit("best", peak=0.5, camera="front"),
        hit("near", peak=0.46, camera="front", start=10),
        hit("far", peak=0.3, camera="front", start=20),
        hit("other-cam", peak=0.31, camera="back", start=30),
    ]
    ids = {r["video_id"] for r in search(client).json()["results"]}
    assert ids == {"best", "near", "other-cam"}, "the cut-off is per camera, so a weaker camera is still shown"


@pytest.mark.parametrize(
    "peaks,kept",
    [
        ([0.5, 0.45, 0.44], ["a", "b"]),  # 0.45 is exactly 90 % of 0.5, the boundary is kept
        ([0.5, None, 0.1], ["a", "b"]),  # no peak score (older VSS): kept unfiltered
        ([None, None], ["a", "b"]),
        ([0.2, 0.2], []),  # both under the absolute minimum
    ],
)
def test_the_peak_filters_at_their_boundaries(monkeypatch, peaks, kept):
    set_peak_filters(monkeypatch, 0.23, 0.9)
    results = [{"id": name, "peak_score": peak, "source": "upload", "score": peak} for name, peak in zip("abcd", peaks, strict=False)]
    filtered, raw = vss_search._filter_and_score(results)
    assert [r["id"] for r in filtered] == kept and raw == len(results)


def test_uploads_are_cut_relative_to_the_best_upload_not_the_best_live_clip(monkeypatch):
    set_peak_filters(monkeypatch, 0.0, 0.9)
    results = [
        {"id": "live", "peak_score": 0.9, "source": "live", "host": HOST, "camera": "a", "score": 1.0},
        {"id": "upload", "peak_score": 0.3, "source": "upload", "score": 0.3},
    ]
    assert [r["id"] for r in vss_search._filter_and_score(results)[0]] == ["live", "upload"]


def test_scores_of_several_scopes_are_rescaled_to_the_best_peak(client, vss, monkeypatch):
    """Every VSS query ranks its own top hit 1.0; across UAV queries the raw peak similarity is compared instead."""
    set_peak_filters(monkeypatch, 0.0)
    vss.hits = [hit("top", score=1.0, peak=0.4, camera="a"), hit("half", score=1.0, peak=0.2, camera="b", start=10)]
    scores = {r["video_id"]: r["score"] for r in search(client).json()["results"]}
    assert scores == {"top": 1.0, "half": 0.5}
    assert {r["video_id"]: r["score"] for r in search(client, tags="x").json()["results"]} == {"top": 1.0, "half": 1.0}, "one scope keeps VSS's score"


@pytest.mark.parametrize("mode,kept", [("crops", {"car", "nolabel"}), ("strict", {"car"}), ("off", {"car", "nolabel", "tree"})])
def test_object_words_in_the_query_filter_by_detected_label(client, vss, monkeypatch, mode, kept):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_OBJECT_MATCH", mode)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.0)
    vss.hits = [hit("car", camera="front", label="car"), hit("tree", camera="front", label="tree", start=10), hit("nolabel", camera="front", start=20)]
    assert {r["video_id"] for r in search(client, "a red car").json()["results"]} == kept


def test_one_busy_camera_cannot_crowd_out_the_others(client, vss, monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_MAX_RESULTS", 2)
    monkeypatch.setattr(vss_search, "VSS_SEARCH_MIN_PEAK_SCORE", 0.0)
    vss.hits = [hit(f"f{i}", score=0.9 - i / 100, camera="front", start=i * 10) for i in range(5)] + [hit("b0", score=0.1, camera="back", start=99)]
    body = search(client).json()
    assert [r["video_id"] for r in body["results"]] == ["f0", "b0", "f1"], "results alternate between cameras, at most VSS_MAX_RESULTS each"
    assert body["total_matches"] == 6 and body["filtered_out"] == 3


def test_diversifying_keeps_each_cameras_order_and_groups_uploads():
    results = [
        {"id": "a1", "source": "live", "host": HOST, "camera": "a"},
        {"id": "a2", "source": "live", "host": HOST, "camera": "a"},
        {"id": "u1", "source": "upload"},
        {"id": "b1", "source": "live", "host": OTHER, "camera": "a"},
        {"id": "u2", "source": "upload"},
    ]
    assert [r["id"] for r in vss_search._diversify_by_camera(results)] == ["a1", "u1", "b1", "a2", "u2"]
    assert [r["id"] for r in vss_search._cap_per_camera(results, 1)] == ["a1", "u1", "b1"]


# ── failures ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "reply,status,detail",
    [
        ((400, {"message": ["query too vague", "try again"]}), 400, "VSS search failed: query too vague; try again"),
        ((500, {"detail": "boom"}), 502, "VSS search failed: boom"),
        ((404, b"<html>"), 502, "VSS search failed: HTTP 404"),
        ((200, b"not json", "application/json"), 502, "VSS returned an invalid response"),
    ],
)
def test_a_failing_vss_query_is_mapped_to_a_400_or_502(client, vss, reply, status, detail):
    vss.add("POST", r"/search/query", reply, first=True)
    response = search(client)
    assert response.status_code == status and response.json()["detail"] == detail


def test_vss_being_down_is_a_502(client, vss_down):
    response = search(client)
    assert response.status_code == 502 and response.json()["detail"] == "Cannot reach the VSS search service."


@pytest.mark.parametrize("failure", [(500, {"detail": "x"}), (200, b"<html>proxy error</html>")], ids=["error", "not-json"])
def test_one_failing_scope_does_not_lose_the_others(client, vss, failure):
    register_cameras((HOST, "front"), (OTHER, "front"))

    def one_scope_fails(_path, _query, body):
        return failure if body.get("tags") == OTHER else (200, {"results": [{"results": [hit(camera="front")]}]})

    vss.add("POST", r"/search/query", one_scope_fails, first=True)
    response = search(client)
    assert response.status_code == 200 and len(response.json()["results"]) == 1 and OTHER in queried_tags(vss)


@pytest.mark.parametrize("body", [["a", "list"], "text", 42], ids=["list", "string", "number"])
def test_an_error_body_of_any_json_shape_gives_the_status_code_as_the_message(body):
    assert vss_search._upstream_message(httpx.Response(500, json=body)) == "HTTP 500"


def test_when_every_scope_fails_the_first_failure_is_reported(client, vss):
    register_cameras((HOST, "front"), (OTHER, "front"))
    vss.add("POST", r"/search/query", lambda _p, _q, body: (400 if body.get("tags") is None else 500, {"detail": str(body.get("tags"))}), first=True)
    response = search(client)
    assert response.status_code == 400 and response.json()["detail"] == "VSS search failed: None"


# ── object paths ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path,ok",
    [
        ("bucket/a/source.mp4", True),
        ("b/segments/1.mp4", True),
        ("a/...", True),
        ("a/../b", False),
        ("a//b", False),
        ("a/./b", False),
        ("/a/b", False),
        ("a/b c", False),
        ("a/b;c", False),
        ("a/%2e%2e/b", False),
        ("a\\b", False),
        ("", False),
    ],
)
def test_object_path_safety(path, ok):
    assert vss_search._is_safe_object_path(path) is ok


@pytest.mark.parametrize(
    "value,expected",
    [
        ("/video-summary/v1/source.mp4", "video-summary/v1/source.mp4"),
        (" /b/v.mp4 ", "b/v.mp4"),
        ("video-summary/v1", None),
        ("/b/v/download", None),
        ("/b/v?x=1", None),
        ("http://minio:9000/b/v.mp4", None),
        (None, None),
        (3, None),
        ("/a/../b", None),
    ],
)
def test_object_path_from_url(value, expected):
    assert vss_search._object_path_from_url(value) == expected


@pytest.mark.parametrize(
    "metadata,video,expected",
    [
        ({"video_rel_url": "/b/rel.mp4", "video_url": "/b/url.mp4"}, None, "b/rel.mp4"),
        ({"video_rel_url": "/b/x/download", "video_url": "/b/url.mp4"}, None, "b/url.mp4"),
        ({}, {"dataStore": {"bucket": "bk"}, "url": "/x/y.mp4"}, "bk/x/y.mp4"),
        ({}, {"dataStore": {"bucket": "bk"}, "url": "../y.mp4"}, None),
        ({"video_id": "v9", "bucket_name": "bk"}, None, "bk/v9/source.mp4"),
        ({"video_id": "v9"}, None, f"{vss_search.VSS_DATASTORE_BUCKET}/v9/source.mp4"),
        ({"video_id": "../v"}, None, None),
        ({}, None, None),
    ],
)
def test_object_path_resolution_order(metadata, video, expected):
    assert vss_search._resolve_object_path(metadata, video) == expected


@pytest.mark.parametrize(
    "metadata,expected",
    [
        (
            {"video_id": "v", "best_frame_info": {"timestamp": 12.3456, "media_path": "segments/1.mp4"}, "bucket_name": "b"},
            {"video_id": "v", "timestamp": 12.346, "bucket_name": "b", "media_path": "segments/1.mp4"},
        ),
        ({"video_id": "v", "seek_timestamp": -5}, {"video_id": "v", "timestamp": 0.0}),
        ({"video_id": "v", "seek_timestamp": 1, "bucket_name": "a b"}, {"video_id": "v", "timestamp": 1.0}),
        ({"video_id": "v", "seek_timestamp": 1, "media_path": "../etc/passwd"}, {"video_id": "v", "timestamp": 1.0}),
        ({"video_id": "../x", "seek_timestamp": 1}, None),
        ({"video_id": "v"}, None),
        ({"video_id": "v", "seek_timestamp": "soon"}, None),
    ],
    ids=["best-frame", "negative-time-clamped", "unsafe-bucket-dropped", "unsafe-media-path-dropped", "unsafe-id", "no-time", "time-not-a-number"],
)
def test_frame_parameters_prefer_the_best_frame_and_drop_unsafe_values(metadata, expected):
    assert vss_search._frame_params(metadata) == expected


@pytest.mark.parametrize(
    "media_path,offset,expected",
    [
        (f"segments/{EPOCH}.mp4", 5, "2027-01-15T08:00:05+00:00"),
        (f"segments/{EPOCH}.mp4", None, "2027-01-15T08:00:00+00:00"),
        ("segments/abc.mp4", 0, None),
        ("segments/12345678.mp4", 0, None),  # too short to be a Unix time
        (f"other/{EPOCH}.mp4", 0, None),
        (None, 0, None),
    ],
)
def test_live_segments_are_named_after_their_start_time(media_path, offset, expected):
    assert vss_search._live_captured_at(media_path, offset) == expected


@pytest.mark.parametrize(
    "tags,expected",
    [(["uav", " a ", ""], ["uav", "a"]), ("uav, a,,b", ["uav", "a", "b"]), (None, []), (5, [])],
    ids=["list", "comma-separated", "none", "number"],
)
def test_tags_may_arrive_as_a_list_or_a_comma_separated_string(tags, expected):
    assert vss_search._as_tag_list(tags) == expected


@pytest.mark.parametrize(
    "metadata,stream,expected",
    [
        ({"sensor_id": HOST_FRONT, "tags": ["uav", "x", "y"]}, None, ("front", HOST)),
        ({"live_stream_name": HOST_FRONT}, None, ("front", HOST)),
        ({"sensor_id": "unknown", "tags": ["uav", "10.0.0.9", "rear"]}, None, ("rear", "10.0.0.9")),
        ({"tags": ["other", "10.0.0.9", "rear"]}, None, (None, None)),
        ({}, {"stream_name": "uav-legacy-cam"}, ("uav-legacy-cam", None)),
        ({}, None, (None, None)),
    ],
    ids=["sensor-id-over-tags", "live-stream-name", "tags", "tags-not-from-this-app", "stream-name", "nothing"],
)
def test_attribution_prefers_the_sensor_id_then_the_tags_then_the_stream(metadata, stream, expected):
    register_cameras((HOST, "front"))
    assert vss_search._attribute_result(metadata, stream) == expected


# ── which object words in a query pick a label ─────────────────────────────────


@pytest.mark.parametrize(
    "query,labels",
    [
        ("a red car on the road", {"car"}),
        ("Pickup truck near the SUV", {"car", "truck"}),
        ("people and a bus", {"person", "bus"}),
        ("vehicles", {"car", "truck", "bus", "motorcycle"}),
        ("a boat, an aircraft; bike-lane", {"boat", "airplane", "bicycle"}),
        ("sunny day over the field", set()),
        ("", set()),
        # a word that only contains an object word is not that object
        ("business center", set()),
        ("scarf", set()),
        ("caravan", set()),
        ("carpet and busy street", set()),
        ("manhole", set()),
    ],
)
def test_only_whole_words_of_the_query_pick_an_object_label(query, labels):
    assert vss_search._query_labels(query) == labels


@pytest.mark.parametrize(
    "mode,kept",
    [("crops", ["car", "no-label", "empty-label"]), ("strict", ["car"]), ("off", ["car", "truck", "no-label", "empty-label"])],
)
def test_a_wrong_class_crop_is_dropped_but_a_hit_without_a_crop_depends_on_the_mode(monkeypatch, mode, kept):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_OBJECT_MATCH", mode)
    hits = [{"id": "car", "detected_label": "car"}, {"id": "truck", "detected_label": "truck"}, {"id": "no-label"}, {"id": "empty-label", "detected_label": ""}]
    assert [r["id"] for r in vss_search._filter_by_label(hits, {"car"})] == kept


def test_without_a_label_in_the_query_nothing_is_filtered(monkeypatch):
    monkeypatch.setattr(vss_search, "VSS_SEARCH_OBJECT_MATCH", "strict")
    hits = [{"detected_label": "truck"}, {}]
    assert vss_search._filter_by_label(hits, set()) == hits


# ── /api/search-video ─────────────────────────────────────────────────────────


class _Body(httpx.AsyncByteStream):
    """A response body that is streamed, as the object store's is (a bytes body would arrive already read)."""

    def __init__(self, data: bytes):
        self.data = data

    async def __aiter__(self):
        yield self.data


class MockVssHttp:
    """Answers every VSS client request with `reply` ((status, body, headers) or an exception to raise); `requests` holds what was sent."""

    def __init__(self, reply):
        self.reply = reply
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        status, body, headers = self.reply
        return httpx.Response(status, stream=_Body(body), headers=headers)


@pytest.fixture
def store(monkeypatch):
    """The VSS object store, serving an MP4 by default; previews are off."""
    state = MockVssHttp((200, b"\x00\x00\x00\x18ftypmp42", {"content-type": "application/octet-stream"}))
    monkeypatch.setattr(vss_search, "VSS_ENABLED", True)
    monkeypatch.setattr(vss_search, "_previews_available", lambda: False)
    route_clients_to(monkeypatch, transport=httpx.MockTransport(state))
    return state


def get_video(client, path="b/v.mp4", **params):
    return client.get("/api/search-video", params={"path": path, **params})


@pytest.mark.parametrize("path,status", [("../etc/passwd", 400), ("bucket", 400), ("a/../b", 400), ("a b/c", 400), ("a/%2e%2e/b", 400), ("ab", 422)])
def test_the_search_video_route_checks_the_path(client, store, path, status):
    assert get_video(client, path).status_code == status
    assert store.requests == []


@pytest.mark.parametrize(
    "path,content_type",
    [("/b/v1/source.mp4/", "video/mp4"), ("b/v.WEBM", "video/webm"), ("b/v.mkv", "video/x-matroska"), ("b/noext", "application/octet-stream")],
)
def test_the_search_video_route_streams_from_the_object_store(client, store, path, content_type):
    response = get_video(client, path)
    assert response.status_code == 200 and response.headers["content-type"] == content_type and response.content.startswith(b"\x00\x00")
    assert store.requests[0].url.path == "/" + path.strip("/")


def test_a_range_request_is_passed_on_and_the_partial_answer_relayed(client, store):
    store.reply = (206, b"0123", {"content-range": "bytes 0-3/10", "accept-ranges": "bytes", "x-amz-secret": "1"})
    response = client.get("/api/search-video", params={"path": "b/v.mp4"}, headers={"range": "bytes=0-3"})
    assert response.status_code == 206 and response.content == b"0123"
    assert response.headers["content-range"] == "bytes 0-3/10" and "x-amz-secret" not in response.headers
    assert store.requests[0].headers["range"] == "bytes=0-3"


@pytest.mark.parametrize("upstream,status", [(403, 404), (404, 404), (500, 502), (416, 416)])
def test_an_object_store_error_is_a_404_or_502_and_a_bad_range_is_relayed(client, store, upstream, status):
    store.reply = (upstream, b"", {})
    assert get_video(client).status_code == status


def test_an_unreachable_object_store_is_a_502(client, store):
    store.reply = httpx.ConnectError("refused")
    response = get_video(client)
    assert response.status_code == 502 and response.json()["detail"] == "Cannot reach the VSS object store."


@pytest.fixture
def preview(store, monkeypatch, tmp_path):
    """Previews are on; `preview.outcome` is the file `_ensure_preview` returns or the exception it raises."""
    made = tmp_path / "preview.mp4"
    made.write_bytes(b"small")
    state = SimpleNamespace(outcome=made, asked=[])

    async def ensure(path):
        state.asked.append(path)
        if isinstance(state.outcome, Exception):
            raise state.outcome
        return state.outcome

    monkeypatch.setattr(vss_search, "_previews_available", lambda: True)
    monkeypatch.setattr(vss_search, "_ensure_preview", ensure)
    return state


def test_a_preview_is_served_from_the_cache_when_asked_for(client, preview, store):
    response = get_video(client, "/b/v.mp4", preview="1")
    assert response.status_code == 200 and response.content == b"small" and response.headers["x-preview"] == "1"
    assert preview.asked == ["b/v.mp4"] and store.requests == []


def test_a_preview_of_a_missing_video_is_a_404(client, preview, store):
    preview.outcome = vss_search._MediaNotFound("b/v.mp4")
    assert get_video(client, preview="1").status_code == 404 and store.requests == []


def test_a_failed_preview_falls_back_to_the_original(client, preview, store):
    preview.outcome = RuntimeError("ffmpeg exited 1")
    response = get_video(client, preview="1")
    assert response.status_code == 200 and "x-preview" not in response.headers and len(store.requests) == 1


def test_without_preview_the_original_is_streamed(client, preview, store):
    response = get_video(client)
    assert response.status_code == 200 and preview.asked == [] and len(store.requests) == 1


# ── ffmpeg ─────────────────────────────────────────────────────────────────────


class Proc:
    def __init__(self, returncode=0, out=b"data", err=b"", delay=0.0):
        self.returncode, self.out, self.err, self.delay, self.killed, self.stdin_seen = returncode, out, err, delay, False, None

    async def communicate(self, stdin_data=None):
        self.stdin_seen = stdin_data
        await asyncio.sleep(self.delay)
        return self.out, self.err

    def kill(self):
        self.killed = True

    async def wait(self):
        return self.returncode


@pytest.fixture
def ffmpeg(monkeypatch, patch_asyncio):
    """`ffmpeg.proc` is the process the next ffmpeg run gets; `ffmpeg.calls` holds the (args, kwargs) it was started with."""
    state = SimpleNamespace(calls=[], proc=Proc())

    async def create(*args, **kwargs):
        state.calls.append((args, kwargs))
        return state.proc

    monkeypatch.setattr(vss_search, "FFMPEG", "/usr/bin/ffmpeg")
    patch_asyncio(vss_search, create_subprocess_exec=create)
    return state


def test_ffmpeg_gets_an_argument_list_never_a_shell_and_returns_stdout(ffmpeg):
    assert asyncio.run(vss_search._run_ffmpeg(["-i", "x; rm -rf /"], stdin_data=b"in")) == b"data"
    args, kwargs = ffmpeg.calls[0]
    assert args[0] == "/usr/bin/ffmpeg" and args[-2:] == ("-i", "x; rm -rf /") and ffmpeg.proc.stdin_seen == b"in"
    assert kwargs["stdin"] == asyncio.subprocess.PIPE and "shell" not in kwargs


def test_ffmpeg_without_input_reads_no_stdin(ffmpeg):
    asyncio.run(vss_search._run_ffmpeg(["-version"]))
    assert ffmpeg.calls[0][1]["stdin"] == asyncio.subprocess.DEVNULL


def test_a_failing_ffmpeg_reports_its_last_words(ffmpeg):
    ffmpeg.proc = Proc(returncode=1, err=b"x" * 500 + b"moov atom not found")
    with pytest.raises(RuntimeError, match="exited 1: .*moov atom not found") as caught:
        asyncio.run(vss_search._run_ffmpeg([]))
    assert len(str(caught.value)) < 400


def test_a_slow_ffmpeg_is_killed(ffmpeg):
    ffmpeg.proc = Proc(delay=5)
    with pytest.raises(RuntimeError, match="timed out"):
        asyncio.run(vss_search._run_ffmpeg([], timeout=0.01))
    assert ffmpeg.proc.killed


def test_ffmpeg_is_killed_when_the_request_is_cancelled(ffmpeg):
    ffmpeg.proc = Proc(delay=60)

    async def cancel_while_running():
        task = asyncio.ensure_future(vss_search._run_ffmpeg(["-version"]))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_while_running())
    assert ffmpeg.proc.killed


# ── downloading from the object store ──────────────────────────────────────────


def download(tmp_path):
    asyncio.run(vss_search._download_object("bucket/a.mp4", tmp_path / "out"))
    return (tmp_path / "out").read_bytes()


def test_an_object_is_written_to_the_destination(store, tmp_path):
    store.reply = (200, b"video-bytes", {})
    assert download(tmp_path) == b"video-bytes"
    assert store.requests[0].url.path == "/bucket/a.mp4"


@pytest.mark.parametrize(
    "status,error,match", [(403, vss_search._MediaNotFound, None), (404, vss_search._MediaNotFound, None), (500, RuntimeError, "HTTP 500")]
)
def test_a_store_error_is_media_not_found_or_a_runtime_error(store, tmp_path, status, error, match):
    store.reply = (status, b"", {})
    with pytest.raises(error, match=match):
        download(tmp_path)


def test_a_source_video_over_the_limit_is_refused(store, monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "PREVIEW_SOURCE_MAX_BYTES", 5)
    store.reply = (200, b"0123456789", {})
    with pytest.raises(RuntimeError, match="too large"):
        download(tmp_path)


# ── the preview cache ──────────────────────────────────────────────────────────


@pytest.fixture
def previews(monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_DIR", tmp_path / "previews")
    steps = []

    async def download(path, dest):
        steps.append(("download", path))
        dest.write_bytes(b"source")

    async def transcode(args, stdin_data=None, timeout=60.0):
        steps.append(("ffmpeg", args[-1]))
        with open(args[-1], "wb") as out:
            out.write(b"preview")
        return b""

    monkeypatch.setattr(vss_search, "_download_object", download)
    monkeypatch.setattr(vss_search, "_run_ffmpeg", transcode)
    return steps


def test_a_preview_is_made_once_and_then_served_from_the_cache(previews):
    first = asyncio.run(vss_search._ensure_preview("bucket/a.mp4"))
    second = asyncio.run(vss_search._ensure_preview("bucket/a.mp4"))
    assert first == second and first.read_bytes() == b"preview"
    assert [s[0] for s in previews] == ["download", "ffmpeg"]
    assert oct(first.parent.stat().st_mode & 0o777) == "0o700"
    assert [p.name for p in first.parent.iterdir()] == [first.name], "the work folder is removed"


def test_two_requests_for_one_video_transcode_it_once(previews):
    async def both():
        return await asyncio.gather(vss_search._ensure_preview("bucket/b.mp4"), vss_search._ensure_preview("bucket/b.mp4"))

    one, two = asyncio.run(both())
    assert one == two and [s[0] for s in previews].count("ffmpeg") == 1 and not vss_search._preview_locks


def test_a_failed_download_leaves_no_preview_and_frees_the_lock(monkeypatch, previews):
    async def broken(path, dest):
        raise vss_search._MediaNotFound(path)

    monkeypatch.setattr(vss_search, "_download_object", broken)
    with pytest.raises(vss_search._MediaNotFound):
        asyncio.run(vss_search._ensure_preview("bucket/c.mp4"))
    assert not list(vss_search.VSS_PREVIEW_CACHE_DIR.glob("*.mp4")) and not vss_search._preview_locks


def test_a_preview_larger_than_the_cache_limit_is_still_served(monkeypatch, previews):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_MB", 0)  # stands for a clip larger than VSS_PREVIEW_CACHE_MB (minimum 50)
    assert asyncio.run(vss_search._ensure_preview("bucket/huge.mp4")).is_file()


def test_the_oldest_previews_go_first_when_the_cache_is_over_its_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_DIR", tmp_path)
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_MB", 1)
    now = time.time()
    for age, name in enumerate(["old", "middle", "new"]):
        f = tmp_path / f"{name}.mp4"
        f.write_bytes(b"0" * 600_000)
        os.utime(f, (now - (10 - age), now - (10 - age)))
    (tmp_path / "keep.part").write_bytes(b"0" * 600_000)
    vss_search._prune_preview_cache()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.part", "new.mp4"]


def test_a_cache_folder_that_cannot_be_read_is_not_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_CACHE_DIR", tmp_path / "missing")
    vss_search._prune_preview_cache()


@pytest.mark.parametrize("enabled,ffmpeg,available", [(True, None, False), (True, "/usr/bin/ffmpeg", True), (False, "/usr/bin/ffmpeg", False)])
def test_previews_need_ffmpeg_and_the_setting(monkeypatch, enabled, ffmpeg, available):
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_ENABLED", enabled)
    monkeypatch.setattr(vss_search, "FFMPEG", ffmpeg)
    assert vss_search._previews_available() is available


@pytest.fixture
def prewarm(monkeypatch):
    warmed = []

    async def ensure(path):
        warmed.append(path)
        if path.endswith("bad.mp4"):
            raise RuntimeError("boom")

    monkeypatch.setattr(vss_search, "_ensure_preview", ensure)

    def go(results):
        async def scenario():
            vss_search._prewarm_previews(results)
            await asyncio.gather(*vss_search._background_tasks)

        asyncio.run(scenario())
        return warmed

    return go


def test_the_first_videos_of_a_result_list_are_prepared_ahead(monkeypatch, prewarm):
    monkeypatch.setattr(vss_search, "_previews_available", lambda: True)
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_PREWARM", 2)
    results = [{"video_proxy_url": f"/api/search-video?path={p}"} for p in ("b%2Fa.mp4", "b%2Fa.mp4", "b%2Fbad.mp4", "b%2Fthird.mp4")] + [{}]
    assert prewarm(results) == ["b/a.mp4", "b/bad.mp4"], "two distinct videos, the repeat counted once, a failure swallowed"
    assert not vss_search._background_tasks


@pytest.mark.parametrize("available,count", [(False, 2), (True, 0)])
def test_nothing_is_prepared_when_previews_or_prewarming_are_off(monkeypatch, prewarm, available, count):
    monkeypatch.setattr(vss_search, "_previews_available", lambda: available)
    monkeypatch.setattr(vss_search, "VSS_PREVIEW_PREWARM", count)
    assert prewarm([{"video_proxy_url": "/api/search-video?path=b%2Fa.mp4"}]) == []


# ── thumbnails ─────────────────────────────────────────────────────────────────

PNG = (200, b"png", {"content-type": "image/png"})
JPEG = (200, b"jpg", {"content-type": "image/jpeg"})


@pytest.fixture
def frames(store, monkeypatch):
    """VSS answers frame requests with a PNG by default; ffmpeg is installed."""
    monkeypatch.setattr(vss_search, "FFMPEG", "/usr/bin/ffmpeg")
    store.reply = PNG
    return store


def frame(**kw):
    return asyncio.run(vss_search.search_frame(**{"video_id": "v1", "timestamp": 3.0, "bucket_name": None, "media_path": None, "width": None, **kw}))


@pytest.mark.parametrize(
    "params,status",
    [
        ({"video_id": "../x", "timestamp": 1}, 422),
        ({"video_id": "v", "timestamp": -1}, 422),
        ({"video_id": "v", "timestamp": 1, "width": 10}, 422),
        ({"video_id": "v", "timestamp": 1, "bucket_name": "a/b"}, 422),
        ({"video_id": "v"}, 422),
        ({"video_id": "v", "timestamp": 1, "media_path": "../x"}, 400),
    ],
)
def test_the_search_frame_route_validates_its_input(client, frames, params, status):
    assert client.get("/api/search-frame", params=params).status_code == status and frames.requests == []


def test_a_frame_is_fetched_once_and_then_served_from_the_cache(client, frames):
    frames.reply = JPEG
    params = {"video_id": "cache-me", "timestamp": 1.5}
    first, second = client.get("/api/search-frame", params=params), client.get("/api/search-frame", params=params)
    assert first.status_code == second.status_code == 200 and second.content == b"jpg"
    assert len(frames.requests) == 1


def test_a_resized_thumbnail_is_a_jpeg_and_is_cached(monkeypatch, frames):
    async def resize(args, stdin_data=None, timeout=60.0):
        assert any("scale='min(320,iw)'" in a for a in args) and stdin_data == b"png"
        return b"jpeg"

    monkeypatch.setattr(vss_search, "_run_ffmpeg", resize)
    first = frame(width=320)
    assert first.body == b"jpeg" and first.media_type == "image/jpeg"
    assert frame(width=320).body == b"jpeg" and len(frames.requests) == 1


def test_a_failed_resize_serves_the_full_size_frame(monkeypatch, frames):
    async def broken(*a, **k):
        raise RuntimeError("ffmpeg exited 1")

    monkeypatch.setattr(vss_search, "_run_ffmpeg", broken)
    result = frame(width=320)
    assert result.body == b"png" and result.media_type == "image/png"
    assert not vss_search._thumbnail_cache, "only JPEGs are cached"


def test_the_thumbnail_cache_is_bounded_and_drops_the_least_recently_used(monkeypatch, frames):
    monkeypatch.setattr(vss_search, "THUMBNAIL_CACHE_ENTRIES", 2)
    frames.reply = JPEG
    for t in (1.0, 2.0, 1.0, 3.0):
        frame(timestamp=t)
    assert [key[1] for key in vss_search._thumbnail_cache] == [1.0, 3.0] and len(frames.requests) == 3


@pytest.mark.parametrize(
    "reply,status,detail",
    [
        ((404, b"", {}), 404, "Frame not available"),
        ((400, b"", {}), 404, "Frame not available"),
        ((500, b"", {}), 502, "Frame not available"),
        ((200, b"<html>", {"content-type": "text/html"}), 502, "Frame not available"),
        (httpx.ConnectError("refused"), 502, "Cannot reach the VSS search service."),
    ],
    ids=["missing", "bad-request", "server-error", "not-an-image", "unreachable"],
)
def test_a_missing_frame_is_a_404_and_any_other_failure_a_502(frames, reply, status, detail):
    """A reply that is not a picture is a gateway problem, not a missing frame."""
    frames.reply = reply
    with pytest.raises(HTTPException) as caught:
        frame()
    assert (caught.value.status_code, caught.value.detail) == (status, detail)


def test_the_frame_request_passes_the_bucket_and_a_safe_media_path_on(frames):
    frame(bucket_name="b", media_path="a/b.mp4")
    assert dict(frames.requests[0].url.params) == {"video_id": "v1", "timestamp": "3.0", "bucket_name": "b", "media_path": "a/b.mp4"}
