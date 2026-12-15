#!/usr/bin/env python3
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Validates ground-truth files (eval/*.jsonl) against the schema in docs/user-guide/benchmarks.md.

Standard library only, no network. With --pdf-dir, also checks that gold pages exist in the
downloaded demo PDFs (needs pypdf; skipped with a note if it is not installed).

Usage: tools/validate_eval.py eval/questions.jsonl [eval/demo-questions.jsonl ...] [--pdf-dir data/demo]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
FIELDS = {
    "id": str,
    "question": str,
    "lang": str,
    "corpus": str,
    "gold_doc": (str, type(None)),
    "gold_pages": list,
    "gold_figures": list,
    "answer_type": str,
    "reference_answer": (str, type(None)),
    "review": str,
}
ANSWER_TYPES = {"sop", "fact", "figure", "out_of_corpus"}
LANGS = {"en", "pl"}
CORPORA = {"C-S", "C-M", "C-L"}
REVIEW = {"draft", "reviewed", "signed_off"}


def manifest_files() -> set[str]:
    path = APP_DIR / "config" / "demo" / "manifest.yaml"
    if not path.is_file():
        return set()
    return set(re.findall(r"^\s*file:\s*(\S+)\s*$", path.read_text(encoding="utf-8"), re.M))


def validate_record(q: dict, docs: set[str]) -> list[str]:
    errors = []
    for key, typ in FIELDS.items():
        if key not in q:
            errors.append(f"missing field {key}")
        elif not isinstance(q[key], typ):
            errors.append(f"{key} has type {type(q[key]).__name__}")
    extra = set(q) - set(FIELDS)
    if extra:
        errors.append(f"unknown fields {sorted(extra)}")
    if errors:
        return errors
    if not q["question"].strip():
        errors.append("empty question")
    if q["lang"] not in LANGS:
        errors.append(f"lang {q['lang']!r} not in {sorted(LANGS)}")
    if q["corpus"] not in CORPORA:
        errors.append(f"corpus {q['corpus']!r} not in {sorted(CORPORA)}")
    if q["answer_type"] not in ANSWER_TYPES:
        errors.append(f"answer_type {q['answer_type']!r} not in {sorted(ANSWER_TYPES)}")
    if q["review"] not in REVIEW:
        errors.append(f"review {q['review']!r} not in {sorted(REVIEW)}")
    if q["answer_type"] == "out_of_corpus":
        if q["gold_doc"] is not None or q["gold_pages"] or q["gold_figures"]:
            errors.append("out_of_corpus questions must not have gold_doc, gold_pages or gold_figures")
    else:
        if not q["gold_doc"]:
            errors.append("in-corpus question without gold_doc")
        elif docs and q["gold_doc"] not in docs:
            errors.append(f"gold_doc {q['gold_doc']!r} is not in config/demo/manifest.yaml")
        if not q["gold_pages"]:
            errors.append("in-corpus question without gold_pages")
        if any(not isinstance(p, int) or isinstance(p, bool) or p < 1 for p in q["gold_pages"]):
            errors.append("gold_pages must be 1-based PDF page numbers")
        if q["gold_pages"] != sorted(set(q["gold_pages"])):
            errors.append("gold_pages must be sorted and unique")
        if q["answer_type"] == "figure" and not q["gold_figures"]:
            errors.append("figure question without gold_figures")
    return errors


def page_counts(pdf_dir: Path, names: set[str]) -> dict[str, int] | None:
    try:
        import pypdf  # noqa: PLC0415
    except ImportError:
        print("note: pypdf not installed; page range check skipped")
        return None
    counts = {}
    for name in names:
        path = pdf_dir / name
        if path.is_file():
            counts[name] = len(pypdf.PdfReader(str(path)).pages)
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--pdf-dir", type=Path, help="check gold pages against the PDFs in this directory")
    args = ap.parse_args()
    docs = manifest_files()
    failures = 0
    records: list[tuple[Path, int, dict]] = []
    for path in args.files:
        ids: set[str] = set()
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                q = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"{path}:{n}: invalid JSON: {exc}")
                failures += 1
                continue
            errs = validate_record(q, docs) if isinstance(q, dict) else ["record is not an object"]
            if isinstance(q, dict) and q.get("id") in ids:
                errs.append(f"duplicate id {q['id']}")
            ids.add(q.get("id") if isinstance(q, dict) else None)
            for e in errs:
                print(f"{path}:{n}: {q.get('id', '?') if isinstance(q, dict) else '?'}: {e}")
            failures += bool(errs)
            if not errs:
                records.append((path, n, q))
        print(f"{path}: {len(ids)} records")
    if args.pdf_dir:
        counts = page_counts(args.pdf_dir, {q["gold_doc"] for _, _, q in records if q["gold_doc"]})
        for path, n, q in records if counts is not None else []:
            total = counts.get(q["gold_doc"])
            if total is None:
                continue
            bad = [p for p in q["gold_pages"] if p > total]
            if bad:
                print(f"{path}:{n}: {q['id']}: gold pages {bad} beyond the last page ({total})")
                failures += 1
    if failures:
        print(f"FAILED: {failures} invalid records")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
