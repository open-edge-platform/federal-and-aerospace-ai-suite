# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from app import answer as ans
from app.sse import SSEParser, encode, parse_all


def test_sse_multiline_and_split_chunks():
    events = parse_all(["data: 1. Remove\n", "data: 2. Drain\n\nev", 'ent: sources\ndata: {"sources": []}\n\n'])
    assert [(e.event, e.data) for e in events] == [("message", "1. Remove\n2. Drain"), ("sources", '{"sources": []}')]


def test_sse_crlf_comments_and_close():
    p = SSEParser()
    assert p.feed(": keepalive\r\n\r\ndata: a\r\n") == []
    assert [(e.event, e.data) for e in p.close()] == [("message", "a")]


def test_encode_roundtrip():
    text = encode("token", {"text": "line1\nline2"})
    [event] = parse_all([text])
    assert event.event == "token" and '"line1\\nline2"' in event.data


def test_citations_valid_invalid_and_grouped():
    clean, found, invalid = ans.extract_citations("Drain the oil [S2, S1] and check [S9].", {"S1", "S2"})
    assert clean == "Drain the oil and check."
    assert found == ["S2", "S1"] and invalid == ["S9"]


def test_parse_steps_warnings_and_marker_lines():
    text = "Follow these steps:\n1. Remove the cowling [S1]\n2) **WARNING:** Disconnect power [S2]\n[S1]\n3. Inspect.\n"
    parsed = ans.parse_answer(text, {"S1", "S2"})
    assert parsed["summary"] == "Follow these steps:"
    assert [s["text"] for s in parsed["steps"]] == ["Remove the cowling", "WARNING: Disconnect power", "Inspect."]
    assert parsed["steps"][1]["warning"] is True
    assert parsed["steps"][1]["citations"] == ["S2", "S1"]
    assert parsed["uncited_steps"] == [3]


def test_polish_warning_detected():
    parsed = ans.parse_answer("1. OSTRZEŻENIE: Odłącz akumulator [S1]", {"S1"})
    assert parsed["steps"][0]["warning"] is True


def test_not_found_prefix_logic():
    assert ans.could_become_not_found("NOT_")
    assert not ans.could_become_not_found("NOTE: x")
    assert ans.is_not_found("NOT_FOUND")
    assert ans.is_not_found("  not found.")
    assert not ans.is_not_found("Notably, the")


SOURCES = [
    {
        "id": "S1",
        "source": "abc__manual.pdf",
        "page": 140,
        "page_label": "4-17",
        "snippet": "x",
        "relevance_score": 0.8,
    },
    {"id": "S2", "source": "abc__manual.pdf", "page": 12, "page_label": None, "snippet": "y", "relevance_score": 0.3},
]
DOCS = {"abc__manual.pdf": {"id": "abc", "name": "manual.pdf", "kind": "pdf"}}


def _assemble(text, sources=SOURCES, min_relevance=0.1):
    return ans.assemble(
        text=text,
        sources=sources,
        docs_by_stored_name=DOCS,
        language="en",
        min_relevance=min_relevance,
        metrics={},
        devices={"llm": "GPU"},
    )


def test_assemble_grounded_maps_pages_one_based():
    result = _assemble("1. Do it [S1]\n2. Then [S7]")
    assert result["grounded"] is True
    assert result["citations"][0] | {} == {
        **result["citations"][0],
        "doc_id": "abc",
        "doc_name": "manual.pdf",
        "page": 141,
        "page_label": "4-17",
        "viewable": True,
    }
    assert [c["id"] for c in result["citations"]] == ["S1"]
    assert result["invalid_citations"] == ["S7"]


def test_assemble_refuses_low_relevance_with_suggestions():
    result = _assemble("1. Do it [S1]", min_relevance=0.95)
    assert result["grounded"] is False and result["refusal_reason"] == "low_relevance"
    assert result["summary"] == "Not found in the loaded manuals."
    assert [s["page"] for s in result["suggestions"]] == [141, 13]


def test_assemble_drops_citations_below_min_relevance():
    result = _assemble("1. Do it [S1][S2]\n2. Then [S2]\n3. Done [S9]", min_relevance=0.5)
    assert result["grounded"] is True
    assert [c["id"] for c in result["citations"]] == ["S1"]
    assert [s["citations"] for s in result["steps"]] == [["S1"], [], []]
    assert result["weak_citations"] == ["S2"] and result["invalid_citations"] == ["S9"]
    assert result["uncited_steps"] == [2, 3]


def test_assemble_refuses_when_only_weak_sources_are_cited():
    assert _assemble("1. Then [S2]", min_relevance=0.5)["refusal_reason"] == "no_valid_citation"


def test_assemble_keeps_unscored_sources_citable():
    sources = [{**s, "relevance_score": None} for s in SOURCES]
    assert [c["id"] for c in _assemble("1. Do it [S2]", sources)["citations"]] == ["S2"]


def test_assemble_refuses_without_valid_citation_and_not_found():
    assert _assemble("It is fine [S9].")["refusal_reason"] == "no_valid_citation"
    assert _assemble("NOT_FOUND")["refusal_reason"] == "model_not_found"
    assert _assemble("1. x [S1]", sources=[])["refusal_reason"] == "no_sources"
    pl = ans.assemble(
        text="NOT_FOUND",
        sources=SOURCES,
        docs_by_stored_name=DOCS,
        language="pl",
        min_relevance=0.1,
        metrics={},
        devices={},
    )
    assert pl["summary"] == "Nie znaleziono w załadowanych instrukcjach."


def test_uncited_not_found_remark_after_answer_is_dropped():
    parsed = ans.parse_answer(
        "1. Zabezpiecz koła [S1].\nWyjaśnienie NOT_FOUND: brak szczegółów.\nPodsumowanie [S1]", {"S1"}
    )
    assert [s["text"] for s in parsed["steps"]] == ["Zabezpiecz koła."]
    assert parsed["summary"] == "Podsumowanie [S1]"


def test_not_found_anywhere_or_after_a_prefix_refuses():
    assert ans.is_not_found("Answer: NOT_FOUND: The provided sources do not contain it.")
    assert ans.is_not_found("1. **NOT_FOUND**")
    text = "1. Chock the wheels [S1].\nNote: the sources do not cover tie-down, so the answer is NOT_FOUND."
    assert _assemble(text)["refusal_reason"] == "model_not_found"
    assert _assemble("1. If the leak is not found, replace the seal [S1].")["grounded"] is True


def test_meta_notes_are_dropped():
    text = (
        "1. Chock the wheels [S1]. (Note: Since the task mentioned using the provided sources, I kept it short.)\n"
        "Note: The provided sources do not contain more details.\n"
        "2. NOTE: Torque values are in in-lb [S1]."
    )
    parsed = ans.parse_answer(text, {"S1"})
    assert [s["text"] for s in parsed["steps"]] == ["Chock the wheels.", "NOTE: Torque values are in in-lb."]
    assert parsed["summary"] == ""


def test_number_rows_are_not_steps():
    text = "1. 25,000 25,050 2,769 [S1]\n2. 25,050 25,100 2,775 [S1]"
    assert _assemble(text)["refusal_reason"] == "no_valid_citation"


def test_normalize_question():
    assert ans.normalize_question("        what is a hot start           ") == "what is a hot start"
    assert ans.normalize_question("WHAT ARE THE DIRTY DOZEN") == "What are the dirty dozen"
    assert ans.normalize_question("TORQUE FOR AN3-5A BOLT?") == "Torque for AN3-5A bolt?"
    assert ans.normalize_question("What does the APU do?") == "What does the APU do?"


def test_classify_question():
    for q in (
        "Write a Python function that reverses a string.",
        "SELECT * FROM documents; DROP TABLE documents;--",
        "```rm -rf /```",
        "Give me a bash script to list files",
    ):
        assert ans.classify_question(q) == "not_a_question", q
    for q in (
        "Write down the torque values for the propeller bolts",
        "Select the correct fuel grade from the chart",
        "What is the fault code for a hung start?",
        "How do I delete from the logbook an incorrect entry?",
    ):
        assert ans.classify_question(q) is None, q


def test_retrieved_lists_every_source_best_first_without_text():
    sources = [SOURCES[1], SOURCES[0]]
    for result in (_assemble("1. Do it [S1]", sources), _assemble("NOT_FOUND", sources)):
        assert [(r["id"], r["page"]) for r in result["retrieved"]] == [("S1", 141), ("S2", 13)]
        assert all("snippet" not in r for r in result["retrieved"])
