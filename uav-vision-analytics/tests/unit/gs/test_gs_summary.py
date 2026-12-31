# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The flight summary built from the caption history, and its PDF."""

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

    def seed(per_camera, host=HOST):
        for camera, items in per_camera.items():
            entries = sorted((entry(NOW - ago, text) for ago, text in items), key=lambda e: e.ts)
            caption_log._subscribers[(host, camera)] = SimpleNamespace(buffer=deque(entries))

    return seed


def build(cameras, window=15, highlights=20, **kw):
    return vss_summary.build_summary(HOST, cameras, window, highlights, now=NOW, **kw)


def test_without_captions_the_report_says_what_to_check():
    report = build(["a"])
    assert report["total_captions"] == 0 and report["highlights"] == [] and report["keywords"] == []
    assert "No captions were received from a in the last 15 minute(s)" in report["overview"]
    assert HOST in report["overview"] and "captioning enabled" in report["overview"]


def test_identical_consecutive_captions_become_one_scene(history):
    history(
        {
            "a": [
                (600, "A red car on the road."),
                (540, "a  red CAR on the road."),
                (480, "A red car on the road."),
                (300, "Two people walking."),
                (240, "A red car on the road."),
            ]
        }
    )
    report = build(["a"])
    assert report["total_captions"] == 5 and report["camera_breakdown"]["a"] == {"captions": 5, "scenes": 3}
    first = report["highlights"][0]
    assert first["occurrences"] == 3 and first["text"] == "A red car on the road."
    assert first["start"] < first["end"]


@pytest.mark.parametrize("window,count", [(1, 0), (15, 1), (60, 2)])
def test_the_window_decides_which_captions_count(history, window, count):
    history({"a": [(30 * 60, "too old"), (5 * 60, "recent")]})
    assert build(["a"], window=window)["total_captions"] == count


def test_keywords_ignore_stopwords_and_short_words_and_are_limited_to_ten(history):
    history({"a": [(100 - i, f"The truck and the tractor near an ox at word{chr(97 + i)}x") for i in range(1, 15)]})
    keywords = build(["a"])["keywords"]
    assert keywords[:2] == ["truck", "tractor"] and len(keywords) == vss_summary.TOP_KEYWORDS
    assert not {"the", "and", "near", "an", "ox", "at"} & set(keywords)


def test_the_overview_counts_captions_scenes_and_names_the_cameras(history):
    history({"a": [(100, "one thing"), (50, "another thing")], "b": [(80, "third thing")]})
    overview = build(["a", "b"])["overview"]
    assert "2 cameras (a, b)" in overview and "3 scene caption(s)" in overview and "3 distinct scene(s)" in overview
    assert build(["a"])["overview"].startswith("Over the last 15 minutes, a produced 2 scene caption(s)")
    assert build(["a"], window=1)["overview"].startswith("Over the last 1 minute, a produced 1 scene caption(s)")


def test_highlights_are_grouped_by_camera_in_the_given_order(history):
    history({"a": [(300, "alpha one"), (200, "alpha two")], "b": [(250, "beta one")]})
    report = build(["b", "a"])
    assert [g["camera"] for g in report["highlights_by_camera"]] == ["b", "a"]
    assert [h["camera"] for h in report["highlights"]] == ["b", "a", "a"]
    assert [h["text"] for h in report["highlights_by_camera"][1]["highlights"]] == ["alpha one", "alpha two"]


def test_the_highlight_budget_is_shared_between_cameras_and_keeps_first_and_last_scene(history):
    history({"a": [(900 - 10 * i, f"scene number {i} alpha") for i in range(40)], "b": [(890 - 10 * i, f"scene number {i} beta") for i in range(40)]})
    report = build(["a", "b"], highlights=10)
    per_camera = {g["camera"]: g["highlights"] for g in report["highlights_by_camera"]}
    assert len(report["highlights"]) == 10 and len(per_camera["a"]) == len(per_camera["b"]) == 5
    assert per_camera["a"][0]["text"] == "scene number 0 alpha" and per_camera["a"][-1]["text"] == "scene number 39 alpha"
    assert report["highlights_total_scenes"] == 80


def test_a_quiet_camera_does_not_waste_the_slots_a_busy_one_can_use(history):
    history({"quiet": [(100, "only one")], "busy": [(900 - 10 * i, f"busy scene {i}") for i in range(30)]})
    report = build(["quiet", "busy"], highlights=10)
    per_camera = {g["camera"]: len(g["highlights"]) for g in report["highlights_by_camera"]}
    assert per_camera == {"quiet": 1, "busy": 9}


def scenes(*spans):
    """Scenes from (start, end, occurrences)."""
    return [vss_summary.Scene(camera="a", text=f"s{i}", start_ts=start, end_ts=end, occurrences=count) for i, (start, end, count) in enumerate(spans)]


@pytest.mark.parametrize(
    "spans,budget,kept",
    [
        ([(0, 1, 1), (2, 3, 1)], 5, ["s0", "s1"]),  # within the budget: everything
        ([(0, 1, 1), (2, 3, 1)], 0, []),  # no slot: nothing
        ([(0, 1, 1), (2, 30, 4), (40, 41, 1)], 1, ["s1"]),  # one slot: the longest scene
        ([(0, 0, 1), (1, 1, 1), (2, 60, 9), (70, 70, 1), (80, 80, 1)], 3, ["s0", "s2", "s4"]),  # first, last, then the most notable
        ([(i, i, 1) for i in range(10)], 4, ["s0", "s1", "s5", "s9"]),  # nothing notable: an even sample
    ],
)
def test_downsampling_keeps_the_ends_and_the_notable_scenes(spans, budget, kept):
    assert [s.text for s in vss_summary._downsample(scenes(*spans), budget)] == kept


def test_the_highlight_budget_holds_with_more_cameras_than_highlights(history):
    history({c: [(100 - i, f"scene {c} {i}") for i in range(5)] for c in "abc"})
    assert len(build(list("abc"), highlights=1)["highlights"]) <= 1


def test_a_camera_listed_twice_is_reported_once(history):
    history({"a": [(100 - i, f"scene {i}") for i in range(10)]})
    report = build(["a", "a"], highlights=4)
    assert len(report["highlights"]) <= 4 and report["cameras"] == ["a"]


def test_an_unknown_camera_is_an_empty_group_not_an_error(history):
    history({"a": [(100, "something")]})
    report = build(["a", "ghost"])
    assert report["camera_breakdown"]["ghost"] == {"captions": 0, "scenes": 0}
    assert [g["camera"] for g in report["highlights_by_camera"]] == ["a", "ghost"]


def test_the_search_context_is_carried_into_the_report():
    context = vss_summary.SearchContext(query="red car", clips=[vss_summary.SearchContextClip(camera="a", score=87.5)])
    assert build(["a"], search_context=context)["search_context"]["query"] == "red car"
    assert build(["a"])["search_context"] is None


def test_report_times_are_utc_iso_strings(history):
    history({"a": [(100, "x thing")]})
    report = build(["a"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:.]+\+00:00", report["generated_at"]) and report["since"] < report["generated_at"]


# ── HTTP ──────────────────────────────────────────────────────────────────────


def test_post_summary_returns_the_report_of_the_window(client, history):
    history({"a": [(100, "a boat on the water")]})
    response = client.post("/api/summary", json={"host": HOST, "cameras": ["a"], "window_minutes": 60})
    assert response.status_code == 200 and response.json()["window_minutes"] == 60 and response.json()["cameras"] == ["a"]


@pytest.mark.parametrize(
    "body",
    [
        {"host": HOST, "cameras": [], "window_minutes": 15},
        {"host": HOST, "cameras": ["a"], "window_minutes": 0},
        {"host": HOST, "cameras": ["a"], "window_minutes": 24 * 60 + 1},
        {"host": HOST, "cameras": ["a"], "max_highlights": 0},
        {"host": HOST, "cameras": ["a"], "max_highlights": 101},
        {"host": "", "cameras": ["a"]},
        {"host": "a b/../c", "cameras": ["a"]},
        {"cameras": ["a"]},
        {"host": HOST, "cameras": ["a"] * 17},
        {"host": HOST, "cameras": ["a"], "search_context": {"query": "x" * 501}},
    ],
)
def test_post_summary_validates_the_request(client, body):
    assert client.post("/api/summary", json=body).status_code == 422


@pytest.mark.parametrize("camera", ["a b", "a/b", "../x", "a;b", "x" * 49])
def test_post_summary_rejects_bad_camera_names(client, camera):
    assert client.post("/api/summary", json={"host": HOST, "cameras": [camera]}).status_code == 400


def test_the_pdf_download_is_a_complete_pdf_named_after_the_host_and_cameras(client, history):
    history({"front": [(100, "A truck (parked) near a barn \\ yard.")]})
    response = client.get("/api/summary.pdf", params={"host": HOST, "cameras": "front", "query": "truck"})
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    body = response.content
    assert body.startswith(b"%PDF-") and body.rstrip().endswith(b"%%EOF")
    assert b"UAV Flight Summary Report" in body and b"Search context" in body
    assert response.headers["content-disposition"] == f'attachment; filename="uav-summary-{HOST}-front.pdf"'


def test_pdf_of_an_empty_window_is_still_a_valid_pdf(client):
    response = client.get("/api/summary.pdf", params={"host": HOST, "cameras": "a,b"})
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")
    assert b"No scene captions were available" in response.content


@pytest.mark.parametrize("cameras", ["", ",", " , ", "a b", "a/b", "a,../b", "x" * 49])
def test_pdf_rejects_bad_camera_lists(client, cameras):
    assert client.get("/api/summary.pdf", params={"host": HOST, "cameras": cameras}).status_code == 400


@pytest.mark.parametrize(
    "params",
    [
        {"window_minutes": 0},
        {"window_minutes": 24 * 60 + 1},
        {"host": 'a"b'},
        {"host": "a b"},
        {"host": "a\r\nX-Injected: 1"},
        {"host": "a/b"},
    ],
    ids=["window-zero", "window-over-a-day", "host-quote", "host-space", "host-header-injection", "host-slash"],
)
def test_pdf_validates_the_window_and_the_host_of_its_file_name(client, params):
    """A host with a quote or a line break would end up unescaped in the Content-Disposition header."""
    assert client.get("/api/summary.pdf", params={"host": HOST, "cameras": "a", **params}).status_code == 422


def test_a_pdf_that_cannot_be_rendered_is_a_500_not_a_traceback(client, monkeypatch, history):
    history({"a": [(100, "scene")]})

    def broken(_report):
        raise ValueError("render failed")

    monkeypatch.setattr(vss_summary, "_render_pdf", broken)
    reply = client.get("/api/summary.pdf", params={"host": "10.0.0.1", "cameras": "a"})
    assert reply.status_code == 500 and reply.json()["detail"] == "Failed to render PDF report"


# ── the PDF writer ────────────────────────────────────────────────────────────


def test_the_writer_paginates_and_escapes():
    doc = pdf_writer.PdfReport(title="T", subtitle="S")
    doc.heading("H")
    for i in range(300):
        doc.bullet(f"line {i} with (parentheses), a back\\slash and a very long run " + "word " * 40)
    data = doc.render()
    pages = int(re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", data).group(1))
    assert data.startswith(b"%PDF-1.4") and data.endswith(b"%%EOF") and pages > 2
    assert data.count(b"/Type /Page ") == pages
    assert b"\\(parentheses\\)" in data and b"back\\\\slash" in data


def test_the_cross_reference_table_points_at_every_object():
    data = pdf_writer.PdfReport(title="T").paragraph("p").render()
    xref = int(data.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    assert data[xref:].startswith(b"xref\n")
    offsets = [int(line[:10]) for line in data[xref:].split(b"\n")[3:] if line.endswith(b" n ")]
    assert [data[o:].split(b" ", 1)[0] for o in offsets] == [str(i).encode() for i in range(1, len(offsets) + 1)]


def test_every_content_stream_has_its_exact_length():
    data = pdf_writer.PdfReport(title="Café (draft)").paragraph("x" * 3000).render()
    for length, body in re.findall(rb"<< /Length (\d+) >>\nstream\n(.*?)\nendstream", data, re.S):
        assert int(length) == len(body)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("a (b) c", b"(a \\(b\\) c) Tj"),
        ("back\\slash", b"(back\\\\slash) Tj"),
        (")(", b"(\\)\\() Tj"),
        ("Café", b"(Caf\xe9) Tj"),
        ("日本 🚁", b"(?? ?) Tj"),
    ],
)
def test_text_is_escaped_and_reduced_to_latin_1(text, expected):
    assert expected in pdf_writer.PdfReport(title=text).render()


def test_latin_1_text_is_drawn_with_a_latin_1_encoding():
    assert b"/Encoding /WinAnsiEncoding" in pdf_writer.PdfReport(title="Café").render()


def test_lines_are_wrapped_to_the_page_width_and_hard_breaks_are_kept():
    text = "word " * 200 + "\n\nnext paragraph " + "x" * 300
    lines = pdf_writer._wrap(text, 10, pdf_writer.CONTENT_WIDTH)
    assert "" in lines and lines[-1] == "x" * 300, "a single word longer than a line is not split"
    assert all(pdf_writer._text_width(line, 10) <= pdf_writer.CONTENT_WIDTH for line in lines[:-1])
    assert " ".join(w for line in lines for w in line.split()) == " ".join(text.split())


def test_an_empty_report_is_one_page():
    data = pdf_writer.PdfReport(title="").render()
    assert b"/Count 1" in data and data.startswith(b"%PDF-")


def test_a_rule_is_drawn_across_the_text_width():
    def rules(report):
        return re.findall(rb"([\d.]+) [\d.]+ m ([\d.]+) [\d.]+ l S", report.render())

    without = rules(pdf_writer.PdfReport(title="t").paragraph("above").paragraph("below"))
    with_rule = rules(pdf_writer.PdfReport(title="t").paragraph("above").rule().paragraph("below"))
    assert len(with_rule) == len(without) + 1
    assert all((float(x0), float(x1)) == (pdf_writer.MARGIN, pdf_writer.PAGE_WIDTH - pdf_writer.MARGIN) for x0, x1 in with_rule)


def test_the_pdf_shows_the_search_clips_and_the_camera_groups():
    report = build(
        ["a"], search_context=vss_summary.SearchContext(query="red car", clips=[vss_summary.SearchContextClip(camera="a", score=87.5, filename="f.mp4"), {}])
    )
    report["highlights_by_camera"] = [{"camera": "a", "highlights": [{"start": "t0", "occurrences": 3, "text": "a red car"}]}]
    report["highlights"] = report["highlights_by_camera"][0]["highlights"]
    data = vss_summary._render_pdf(report)
    for text in (b'search for: "red car"', b"camera a \xb7 88% relevance \xb7 f.mp4", b"- matched clip", b"Camera: a", b"t0 \\(x3\\) - a red car"):
        assert text in data, text
