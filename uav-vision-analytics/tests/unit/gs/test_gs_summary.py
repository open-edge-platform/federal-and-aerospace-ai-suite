# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GS-10: the flight summary built from the caption history, and its PDF."""
import re
from collections import deque
from types import SimpleNamespace

import pytest

from lib import gs

gs.load()
import caption_log  # noqa: E402
import pdf_writer  # noqa: E402
import vss_summary  # noqa: E402

NOW = 1_800_000_000.0
HOST = "10.0.0.5"


def entry(ts, text):
    return caption_log.CaptionEntry(ts=ts, text=text, raw={})


@pytest.fixture
def history():
    """Seed the caption buffers: history({'cam': [(seconds_ago, 'text'), ...]})."""
    caption_log._subscribers.clear()

    def seed(per_camera, host=HOST):
        for camera, items in per_camera.items():
            entries = sorted((entry(NOW - ago, text) for ago, text in items), key=lambda e: e.ts)
            caption_log._subscribers[(host, camera)] = SimpleNamespace(buffer=deque(entries))
    yield seed
    caption_log._subscribers.clear()


def build(cameras, window=15, highlights=20, **kw):
    return vss_summary.build_summary(HOST, cameras, window, highlights, now=NOW, **kw)


def test_without_captions_the_report_says_what_to_check(history):
    report = build(["a"])
    assert report["total_captions"] == 0 and report["highlights"] == [] and report["keywords"] == []
    assert "No captions were received from a in the last 15 minute(s)" in report["overview"]
    assert HOST in report["overview"] and "captioning enabled" in report["overview"]


def test_identical_consecutive_captions_become_one_scene(history):
    history({"a": [(600, "A red car on the road."), (540, "a  red CAR on the road."), (480, "A red car on the road."),
                   (300, "Two people walking."), (240, "A red car on the road.")]})
    report = build(["a"])
    assert report["total_captions"] == 5 and report["camera_breakdown"]["a"] == {"captions": 5, "scenes": 3}
    first = report["highlights"][0]
    assert first["occurrences"] == 3 and first["text"] == "A red car on the road."
    assert first["start"] < first["end"]


def test_the_window_decides_which_captions_count(history):
    history({"a": [(30 * 60, "too old"), (5 * 60, "recent")]})
    assert build(["a"], window=15)["total_captions"] == 1
    assert build(["a"], window=60)["total_captions"] == 2
    assert build(["a"], window=1)["total_captions"] == 0


def test_keywords_ignore_stopwords_and_are_limited_to_ten(history):
    history({"a": [(100 - i, f"The truck and the tractor near word{chr(97 + i)}x") for i in range(1, 15)]})
    keywords = build(["a"])["keywords"]
    assert "truck" in keywords and "tractor" in keywords
    assert "the" not in keywords and "and" not in keywords and len(keywords) <= vss_summary.TOP_KEYWORDS


def test_the_overview_counts_captions_scenes_and_names_the_cameras(history):
    history({"a": [(100, "one thing"), (50, "another thing")], "b": [(80, "third thing")]})
    overview = build(["a", "b"])["overview"]
    assert "2 cameras (a, b)" in overview and "3 scene caption(s)" in overview and "3 distinct scene(s)" in overview
    single = build(["a"])["overview"]
    assert "Over the last 15 minutes, a produced 2" in single
    assert "1 minute," in build(["a"], window=1)["overview"] or "No captions" in build(["a"], window=1)["overview"]


def test_highlights_are_grouped_by_camera_in_the_given_order(history):
    history({"a": [(300, "alpha one"), (200, "alpha two")], "b": [(250, "beta one")]})
    report = build(["b", "a"])
    assert [g["camera"] for g in report["highlights_by_camera"]] == ["b", "a"]
    assert [h["camera"] for h in report["highlights"]] == ["b", "a", "a"]
    assert [h["text"] for h in report["highlights_by_camera"][1]["highlights"]] == ["alpha one", "alpha two"]


def test_the_highlight_budget_is_shared_between_cameras_and_keeps_first_and_last_scene(history):
    history({"a": [(900 - 10 * i, f"scene number {i} alpha") for i in range(40)],
             "b": [(890 - 10 * i, f"scene number {i} beta") for i in range(40)]})
    report = build(["a", "b"], highlights=10)
    per_camera = {g["camera"]: g["highlights"] for g in report["highlights_by_camera"]}
    assert len(report["highlights"]) <= 10 and len(per_camera["a"]) == len(per_camera["b"]) == 5
    assert per_camera["a"][0]["text"] == "scene number 0 alpha" and per_camera["a"][-1]["text"] == "scene number 39 alpha"
    assert report["highlights_total_scenes"] == 80


def test_a_quiet_camera_does_not_waste_the_slots_a_busy_one_can_use(history):
    history({"quiet": [(100, "only one")], "busy": [(900 - 10 * i, f"busy scene {i}") for i in range(30)]})
    report = build(["quiet", "busy"], highlights=10)
    per_camera = {g["camera"]: len(g["highlights"]) for g in report["highlights_by_camera"]}
    assert per_camera == {"quiet": 1, "busy": 9}


def test_a_unknown_camera_is_an_empty_group_not_an_error(history):
    history({"a": [(100, "something")]})
    report = build(["a", "ghost"])
    assert report["camera_breakdown"]["ghost"] == {"captions": 0, "scenes": 0}
    assert [g["camera"] for g in report["highlights_by_camera"]] == ["a", "ghost"]


def test_the_search_context_is_carried_into_the_report(history):
    context = vss_summary.SearchContext(query="red car", clips=[vss_summary.SearchContextClip(camera="a", score=87.5)])
    assert build(["a"], search_context=context)["search_context"]["query"] == "red car"
    assert build(["a"])["search_context"] is None


def test_report_times_are_utc_iso_strings(history):
    history({"a": [(100, "x thing")]})
    report = build(["a"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:.]+\+00:00", report["generated_at"]) and report["since"] < report["generated_at"]


# ── HTTP ──────────────────────────────────────────────────────────────────────

def test_post_summary(client, history):
    history({"a": [(100, "a boat on the water")]})
    response = client.post("/api/summary", json={"host": HOST, "cameras": ["a"], "window_minutes": 60})
    assert response.status_code == 200 and response.json()["window_minutes"] == 60 and response.json()["cameras"] == ["a"]


@pytest.mark.parametrize("body", [
    {"host": HOST, "cameras": [], "window_minutes": 15}, {"host": HOST, "cameras": ["a"], "window_minutes": 0},
    {"host": HOST, "cameras": ["a"], "window_minutes": 24 * 60 + 1}, {"host": HOST, "cameras": ["a"], "max_highlights": 0},
    {"host": HOST, "cameras": ["a"], "max_highlights": 101}, {"host": "", "cameras": ["a"]}, {"cameras": ["a"]},
    {"host": HOST, "cameras": ["a"] * 17}, {"host": HOST, "cameras": ["a"], "search_context": {"query": "x" * 501}},
])
def test_post_summary_validates_the_request(client, body):
    assert client.post("/api/summary", json=body).status_code == 422


@pytest.mark.parametrize("camera", ["a b", "a/b", "../x", "a;b", "x" * 49])
def test_post_summary_rejects_bad_camera_names(client, camera):
    assert client.post("/api/summary", json={"host": HOST, "cameras": [camera]}).status_code == 400


def test_pdf_download(client, history):
    history({"front": [(100, "A truck (parked) near a barn \\ yard.")]})
    response = client.get("/api/summary.pdf", params={"host": HOST, "cameras": "front", "query": "truck"})
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    body = response.content
    assert body.startswith(b"%PDF-") and body.rstrip().endswith(b"%%EOF")
    assert b"UAV Flight Summary Report" in body and b"Search context" in body
    assert response.headers["content-disposition"] == f'attachment; filename="uav-summary-{HOST}-front.pdf"'


def test_pdf_of_an_empty_window_is_still_a_valid_pdf(client, history):
    response = client.get("/api/summary.pdf", params={"host": HOST, "cameras": "a,b"})
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")
    assert b"No scene captions were available" in response.content


@pytest.mark.parametrize("cameras", ["", ",", "a b", "a/b", "a,../b"])
def test_pdf_rejects_bad_camera_lists(client, cameras):
    assert client.get("/api/summary.pdf", params={"host": HOST, "cameras": cameras}).status_code in (400, 422)


def test_pdf_window_limits(client):
    for window in (0, 24 * 60 + 1):
        assert client.get("/api/summary.pdf", params={"host": HOST, "cameras": "a", "window_minutes": window}).status_code == 422


def test_the_host_in_the_pdf_file_name_is_validated_like_everywhere_else(client):
    """A host with a quote or a line break would end up unescaped in the Content-Disposition header."""
    for host in ('a"b', "a b", "a\r\nX-Injected: 1", "a/b"):
        response = client.get("/api/summary.pdf", params={"host": host, "cameras": "a"})
        assert response.status_code == 422, f"host {host!r} was accepted ({response.status_code})"


# ── the PDF writer ────────────────────────────────────────────────────────────

def test_the_writer_paginates_wraps_and_escapes():
    doc = pdf_writer.PdfReport(title="T", subtitle="S")
    doc.heading("H")
    for i in range(300):
        doc.bullet(f"line {i} with (parentheses), a back\\slash and a very long run " + "word " * 40)
    data = doc.render()
    assert data.startswith(b"%PDF-") and data.count(b"/Type /Page\n") + data.count(b"/Type /Page ") >= 2
    assert b"\\(parentheses\\)" in data and b"back\\\\slash" in data


def test_the_writer_survives_text_outside_latin_1():
    doc = pdf_writer.PdfReport(title="Titel", subtitle="Café – 日本語 ✓")
    doc.paragraph("Ünïcödé and emoji 🚁")
    assert doc.render().startswith(b"%PDF-")
