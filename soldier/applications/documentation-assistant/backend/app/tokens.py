# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Completion token counting for TTFT/TPOT/tokens-per-second.

chatqna-core does not return a usage block, so the
backend re-tokenizes the streamed answer with the LLM's own tokenizer from the
shared model cache. If the tokenizer is not available it falls back to a
character estimate, and the metrics carry `token_count_method` so reports can
tell the two apart.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("docassist.tokens")


@lru_cache(maxsize=4)
def _load(path: str):
    try:
        from tokenizers import Tokenizer

        return Tokenizer.from_file(path)
    except Exception:  # missing package or unreadable file
        log.warning("tokenizer not usable, falling back to estimate")
        return None


class TokenCounter:
    def __init__(self, model_cache_dir: Path):
        self.model_cache_dir = model_cache_dir

    def count(self, model_id: str, text: str) -> tuple[int, str]:
        path = self.model_cache_dir / model_id / "tokenizer.json"
        tokenizer = _load(str(path)) if path.is_file() else None
        if tokenizer is not None:
            return len(tokenizer.encode(text, add_special_tokens=False).ids), "tokenizer"
        return max(1, round(len(text) / 4)) if text else 0, "estimate"
