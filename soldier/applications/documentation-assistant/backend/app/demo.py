# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Demo mode: public-domain FAA handbooks prepared by `make demo-prereq`."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import yaml

from .library import Library
from .limits import LimitError


class Demo:
    def __init__(self, config_dir: Path, demo_dir: Path, eval_dir: Path, library: Library):
        self.manifest_path = config_dir / "demo" / "manifest.yaml"
        self.demo_dir = demo_dir
        self.eval_dir = eval_dir
        self.library = library

    def manifest(self) -> dict:
        with self.manifest_path.open(encoding="utf-8") as f:
            return yaml.safe_load(f)

    def marker(self) -> dict | None:
        path = self.demo_dir / ".ready"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def status(self) -> dict:
        marker = self.marker()
        manifest = self.manifest()
        loaded = {d["name"] for d in self.library.documents() if d["demo"]}
        docs = []
        for d in manifest["documents"]:
            present = (self.demo_dir / d["file"]).is_file()
            docs.append(
                {k: d.get(k) for k in ("id", "title", "file", "pages", "bytes", "license", "corpus")}
                | {"present": present, "loaded": d["file"] in loaded}
            )
        return {
            "available": bool(marker) and all(d["present"] for d in docs if d["id"] in marker.get("documents", [])),
            "prepared_at": marker.get("prepared_at") if marker else None,
            "corpora": manifest.get("corpora", {}),
            "default_corpus": manifest.get("default_corpus"),
            "documents": docs,
        }

    async def load(self, corpus: str | None) -> list[dict]:
        manifest = self.manifest()
        corpus = corpus or manifest.get("default_corpus")
        wanted = manifest.get("corpora", {}).get(corpus)
        if wanted is None:
            raise KeyError(corpus)
        results = []
        for d in manifest["documents"]:
            if d["id"] not in wanted:
                continue
            src = self.demo_dir / d["file"]
            if not src.is_file():
                results.append({"id": d["id"], "status": "missing"})
                continue
            tmp = self.library.new_tmp_path()
            shutil.copyfile(src, tmp)
            try:
                doc = await self.library.add_file(tmp, d["file"], demo=True)
                results.append({"id": d["id"], "status": "queued", "doc_id": doc["id"]})
            except LimitError as exc:
                results.append(
                    {
                        "id": d["id"],
                        "status": "already_loaded" if exc.code == "duplicate" else "rejected",
                        "reason": exc.as_dict(),
                    }
                )
        return results

    def questions(self, language: str | None = None) -> list[dict]:
        """Scripted questions (eval schema). A UI language without its own questions gets the
        English ones (answered in the UI language)."""
        path = self.eval_dir / "demo-questions.jsonl"
        if not path.is_file():
            return []
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

        def pick(lang: str | None) -> list[dict]:
            return [
                {
                    "id": q.get("id"),
                    "question": q.get("question"),
                    "language": q.get("lang", "en"),
                    "doc": q.get("gold_doc"),
                    "expected_pages": q.get("gold_pages", []),
                    "type": q.get("answer_type"),
                }
                for q in rows
                if lang is None or q.get("lang", "en") == lang
            ]

        return pick(language) or (pick("en") if language else [])
