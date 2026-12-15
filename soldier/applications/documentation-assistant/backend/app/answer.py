# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Answer assembly: maps [Sx] markers to page citations and applies the grounding rule."""

from __future__ import annotations

import re
import secrets

NOT_FOUND = "NOT_FOUND"
CITATION_RE = re.compile(r"\[\s*(S\d+(?:\s*[,;]\s*S?\d+)*)\s*\]", re.IGNORECASE)
STEP_RE = re.compile(r"^\s*(?:step\s+|krok\s+)?(\d{1,3})[.)]\s+(.*)$", re.IGNORECASE)
WARNING_RE = re.compile(
    r"^\s*(?:\*\*)?\s*(WARNING|CAUTION|DANGER|NOTE|OSTRZEŻENIE|OSTRZEZENIE|UWAGA|PRZESTROGA|NIEBEZPIECZEŃSTWO)\b",
    re.IGNORECASE,
)

REFUSAL_TEXT = {
    "en": "Not found in the loaded manuals.",
    "pl": "Nie znaleziono w załadowanych instrukcjach.",
}
NOT_A_QUESTION_TEXT = {
    "en": "This does not look like a question about the loaded manuals.",
    "pl": "To nie wygląda na pytanie o załadowane instrukcje.",
}
EMPTY_LIBRARY_TEXT = {
    "en": "No manuals are loaded. Add documents in the Library first.",
    "pl": "Brak załadowanych instrukcji. Najpierw dodaj dokumenty w Bibliotece.",
}
# Longer answers are degenerate output (e.g. table rows), not procedures.
MAX_STEPS = 25
STEP_LINE_RE = re.compile(r"^\s*(?:step\s+|krok\s+)?\d{1,3}[.)]\s", re.IGNORECASE | re.MULTILINE)
NOT_FOUND_ANYWHERE_RE = re.compile(r"\bNOT[_ ]FOUND\b")
_ANSWER_PREFIX_RE = re.compile(r"^(?:[\s*#>\-]+|\d{1,3}[.)]\s*|(?:answer|odpowied[źz])\s*:\s*)+", re.IGNORECASE)
_META_WORDS = r"(?:sources?|źródł\w*|zrodl\w*|task|instructions?|zadani\w*|polecen\w*|NOT_FOUND|provided)"
_META_LINE_RE = re.compile(
    r"^\(?\s*(?:\*\*)?\s*(?:note|uwaga|nb|notatka)\s*(?:\*\*)?\s*:.*" + _META_WORDS, re.IGNORECASE
)
_META_PAREN_RE = re.compile(r"\(\s*(?:note|uwaga|nb)\s*:[^)]*\)", re.IGNORECASE)
_SQL_RE = re.compile(
    r"\b(?:select\s+.+?\s+from|insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+(?:table|database)"
    r"|create\s+table|union\s+select)\b",
    re.IGNORECASE | re.DOTALL,
)
# Plain questions can contain "select ... from"; statements also carry SQL punctuation.
_SQL_PUNCT_RE = re.compile(r";|--|\bselect\s+\*", re.IGNORECASE)
_LANGS = r"(?:python|javascript|typescript|java|rust|golang|bash|powershell|regex|html|css|c\+\+|c#)"
_CODE_REQUEST_RE = re.compile(
    rf"\b(?:write|generate|create|implement)\b.{{0,40}}{_LANGS}|{_LANGS}.{{0,40}}\b(?:function|script|program|class|snippet)\b",
    re.IGNORECASE,
)


def normalize_question(question: str) -> str:
    """Collapses whitespace and turns an all-caps question into sentence case (retrieval is case-sensitive)."""
    text = " ".join(question.split())
    letters = [c for c in text if c.isalpha()]
    if len(letters) >= 4 and sum(c.isupper() for c in letters) >= 0.8 * len(letters):
        # Tokens with digits are part numbers or references: keep them as typed.
        text = " ".join(w if any(c.isdigit() for c in w) else w.lower() for w in text.split(" "))
        text = text[:1].upper() + text[1:]
    return text


def classify_question(question: str) -> str | None:
    """Returns a refusal reason for input that is clearly not a question about the manuals."""
    sql = _SQL_RE.search(question) and _SQL_PUNCT_RE.search(question)
    if "```" in question or sql or _CODE_REQUEST_RE.search(question):
        return "not_a_question"
    return None


def is_not_found(text: str) -> bool:
    head = _ANSWER_PREFIX_RE.sub("", text.strip())
    head = re.sub(r"[^A-Za-z_]", "", head[:40]).upper()
    return head.startswith(NOT_FOUND) or head.startswith("NOTFOUND")


def step_count(text: str) -> int:
    return len(STEP_LINE_RE.findall(text))


def _strip_meta(text: str) -> str:
    return _META_PAREN_RE.sub(lambda m: "" if re.search(_META_WORDS, m.group(0), re.IGNORECASE) else m.group(0), text)


def could_become_not_found(text: str) -> bool:
    """True while the streamed prefix may still turn out to be the NOT_FOUND token."""
    head = text.strip().upper()
    return len(head) < len(NOT_FOUND) and NOT_FOUND.startswith(head)


def _ids(group: str) -> list[str]:
    out = []
    for part in re.split(r"[,;]", group):
        part = part.strip().upper()
        if part:
            out.append(part if part.startswith("S") else f"S{part}")
    return out


def extract_citations(text: str, valid: set[str]) -> tuple[str, list[str], list[str]]:
    """Removes [Sx] markers from `text`. Returns (clean text, valid ids in order, invalid ids)."""
    found: list[str] = []
    invalid: list[str] = []

    def repl(match: re.Match) -> str:
        for cid in _ids(match.group(1)):
            if cid in valid:
                if cid not in found:
                    found.append(cid)
            elif cid not in invalid:
                invalid.append(cid)
        return ""

    clean = CITATION_RE.sub(repl, text)
    clean = re.sub(r"[ \t]+([.,;:!?])", r"\1", clean)
    clean = re.sub(r"[ \t]{2,}", " ", clean).strip()
    return clean, found, invalid


def _strip_markup(text: str) -> str:
    return re.sub(r"^\s*[-*•]\s+", "", text).replace("**", "").strip()


def parse_answer(text: str, valid: set[str]) -> dict:
    """Splits an answer into numbered steps (with citations and warning flags) and summary text."""
    steps: list[dict] = []
    summary: list[str] = []
    invalid: list[str] = []
    all_cited: list[str] = []
    pending_cites: list[str] = []
    for raw in text.splitlines():
        raw = _strip_meta(raw)
        if not raw.strip():
            continue
        match = STEP_RE.match(raw)
        body = match.group(2) if match else raw
        clean, cites, bad = extract_citations(body, valid)
        clean = _strip_markup(clean)
        if not cites and (_META_LINE_RE.match(clean) or NOT_FOUND in clean.upper()):
            # Small models sometimes add an uncited remark about the rules or the sources.
            continue
        if match and clean and sum(c.isalpha() for c in clean) < 3:
            # Rows of bare numbers (copied tables) are not steps.
            continue
        invalid += [b for b in bad if b not in invalid]
        all_cited += [c for c in cites if c not in all_cited]
        if not clean:
            # A line that holds only markers belongs to the previous step.
            if steps:
                steps[-1]["citations"] += [c for c in cites if c not in steps[-1]["citations"]]
            else:
                pending_cites += cites
            continue
        if match:
            steps.append(
                {
                    "n": len(steps) + 1,
                    "text": clean,
                    "warning": bool(WARNING_RE.match(clean)),
                    "citations": cites,
                }
            )
        elif steps and WARNING_RE.match(clean):
            # Warning paragraph between steps: keep it in the procedure flow.
            steps.append({"n": len(steps) + 1, "text": clean, "warning": True, "citations": cites})
        else:
            summary.append(clean + (" " + " ".join(f"[{c}]" for c in cites) if cites else ""))
    if pending_cites and steps:
        steps[0]["citations"] = pending_cites + [c for c in steps[0]["citations"] if c not in pending_cites]
    return {
        "steps": steps,
        "summary": "\n".join(summary),
        "cited": all_cited,
        "invalid_citations": invalid,
        "uncited_steps": [s["n"] for s in steps if not s["citations"]],
    }


def citation_from_source(source: dict, docs_by_stored_name: dict) -> dict:
    doc = docs_by_stored_name.get(source.get("source", ""))
    page = source.get("page")
    return {
        "id": source["id"],
        "doc_id": doc["id"] if doc else None,
        "doc_name": doc["name"] if doc else source.get("source", "").split("__", 1)[-1],
        "page": page + 1 if isinstance(page, int) else None,
        "page_label": source.get("page_label"),
        "snippet": source.get("snippet", ""),
        "relevance_score": source.get("relevance_score"),
        "viewable": bool(doc and doc["kind"] == "pdf" and isinstance(page, int)),
    }


def assemble(
    *,
    text: str,
    sources: list[dict],
    docs_by_stored_name: dict,
    language: str,
    min_relevance: float,
    metrics: dict,
    devices: dict,
) -> dict:
    citations = [citation_from_source(s, docs_by_stored_name) for s in sources]
    by_id = {c["id"]: c for c in citations}
    scores = [c["relevance_score"] for c in citations if c["relevance_score"] is not None]
    top = max(scores) if scores else None
    base = {
        "answer_id": secrets.token_hex(8),
        "language": language,
        "mode": "sop",
        "figures": [],
        "metrics": {**metrics, "devices": devices, "top_relevance": top},
        # Everything chatqna retrieved, best first (page-level; used by make benchmark for hit@k / MRR).
        "retrieved": [
            {k: c[k] for k in ("id", "doc_id", "doc_name", "page", "page_label", "relevance_score")}
            for c in sorted(citations, key=lambda c: -(c["relevance_score"] or 0))
        ],
    }
    reason = None
    # Sources below the grounding threshold cannot back a step.
    confident = {c["id"] for c in citations if c["relevance_score"] is None or c["relevance_score"] >= min_relevance}
    # The model's NOT_FOUND anywhere means it judged the sources insufficient, even after a partial answer.
    not_found = is_not_found(text) or bool(NOT_FOUND_ANYWHERE_RE.search(text))
    parsed = parse_answer(text, confident) if not not_found else None
    if not sources:
        reason = "no_sources"
    elif top is not None and top < min_relevance:
        reason = "low_relevance"
    elif parsed is None:
        reason = "model_not_found"
    elif not parsed["cited"]:
        reason = "no_valid_citation"
    if reason:
        suggestions = sorted(citations, key=lambda c: -(c["relevance_score"] or 0))
        return {
            **base,
            "grounded": False,
            "refusal_reason": reason,
            "steps": [],
            "summary": REFUSAL_TEXT.get(language, REFUSAL_TEXT["en"]),
            "citations": [],
            "suggestions": _dedupe_pages(suggestions),
        }
    used = [by_id[c] for c in parsed["cited"]]
    return {
        **base,
        "grounded": True,
        "refusal_reason": None,
        "steps": parsed["steps"],
        "summary": parsed["summary"],
        "citations": used,
        "suggestions": [],
        "invalid_citations": [c for c in parsed["invalid_citations"] if c not in by_id],
        "weak_citations": [c for c in parsed["invalid_citations"] if c in by_id],
        "uncited_steps": parsed["uncited_steps"],
    }


def _dedupe_pages(citations: list[dict]) -> list[dict]:
    seen, out = set(), []
    for c in citations:
        key = (c["doc_id"], c["page"])
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out
