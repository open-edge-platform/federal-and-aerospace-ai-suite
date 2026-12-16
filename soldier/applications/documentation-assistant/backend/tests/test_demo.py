# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import subprocess
import sys

from app.demo import Demo
from conftest import APP_DIR


def test_demo_questions_follow_the_eval_schema_and_fall_back_to_english(tmp_path):
    demo = Demo(APP_DIR / "config", tmp_path, APP_DIR / "eval", library=None)
    en = demo.questions("en")
    assert en and all(q["language"] == "en" and q["question"] for q in en)
    assert any(q["type"] == "out_of_corpus" and q["expected_pages"] == [] for q in en)
    assert demo.questions("pl") == en
    assert Demo(APP_DIR / "config", tmp_path, tmp_path, library=None).questions("en") == []


def test_demo_questions_prefer_the_requested_language(tmp_path):
    rows = [{"id": "a", "question": "Q en", "lang": "en"}, {"id": "b", "question": "Q pl", "lang": "pl"}]
    (tmp_path / "demo-questions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    demo = Demo(APP_DIR / "config", tmp_path, tmp_path, library=None)
    assert [q["id"] for q in demo.questions("pl")] == ["b"]
    assert len(demo.questions(None)) == 2


def test_eval_files_are_valid():
    files = [APP_DIR / "eval" / "questions.jsonl", APP_DIR / "eval" / "demo-questions.jsonl"]
    result = subprocess.run(
        [sys.executable, str(APP_DIR / "tools" / "validate_eval.py"), *map(str, files)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout
