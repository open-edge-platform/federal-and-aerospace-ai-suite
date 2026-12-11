# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!OpenVINO Whisper transcription on CPU."""

from __future__ import annotations

import logging
import os
from typing import Protocol

import numpy as np

log = logging.getLogger(__name__)

DATA_ROOT = os.path.expanduser("~/.local/share/scenescape-handheld")
MODELS_DIR = os.path.join(DATA_ROOT, "models")
WHISPER_MODEL_DIR = os.path.join(MODELS_DIR, "whisper-tiny.en-int8-ov")
WHISPER_DEVICE = "CPU"
SAMPLE_RATE = 16000


def _whisper_generate(pipe, samples: np.ndarray):
    """!Run Whisper generate without multilingual-only options.

    English-only checkpoints (*.en) reject ``language`` and ``task``.
    """
    try:
        return pipe.generate(samples, max_new_tokens=64)
    except TypeError:
        return pipe.generate(samples)


class Transcriber(Protocol):
    """!Short-utterance speech-to-text."""

    def transcribe(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str: ...


def model_available(model_dir: str = WHISPER_MODEL_DIR) -> bool:
    """!True when an OpenVINO Whisper IR tree is on disk."""
    if not os.path.isdir(model_dir):
        return False
    if not os.path.isfile(os.path.join(model_dir, "config.json")):
        return False
    for name in os.listdir(model_dir):
        if name.endswith(".xml"):
            return True
    return False


class OpenVinoWhisperTranscriber:
    """!Whisper tiny.en INT8 via OpenVINO GenAI, defaulting to CPU."""

    def __init__(self, model_dir: str = WHISPER_MODEL_DIR, device: str = WHISPER_DEVICE):
        self._model_dir = model_dir
        self._device = device
        self._pipe = None
        self._load_error: str | None = None

    def warmup(self) -> bool:
        """!Load/compile the pipeline. Returns False if unavailable."""
        return self._ensure_pipe() is not None

    def transcribe(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        pipe = self._ensure_pipe()
        if pipe is None:
            return ""
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return ""
        if sample_rate != SAMPLE_RATE:
            log.warning("Whisper expected %d Hz, got %d", SAMPLE_RATE, sample_rate)
        try:
            # tiny.en is English-only; OpenVINO GenAI rejects language/task on that model.
            result = _whisper_generate(pipe, samples)
        except Exception:
            log.exception("Whisper transcribe failed")
            return ""
        text = getattr(result, "text", None)
        if text is None:
            text = str(result)
        return str(text).strip()

    def _ensure_pipe(self):
        if self._pipe is not None:
            return self._pipe
        if self._load_error:
            return None
        if not model_available(self._model_dir):
            self._load_error = f"Whisper model missing at {self._model_dir}"
            log.warning(
                "%s — voice commands disabled until install downloads it",
                self._load_error,
            )
            return None
        try:
            import openvino_genai as ov_genai
        except ImportError:
            self._load_error = "openvino-genai is not installed"
            log.warning("%s — pip install openvino-genai", self._load_error)
            return None
        pipeline_cls = getattr(ov_genai, "WhisperPipeline", None) or getattr(
            ov_genai,
            "ASRPipeline",
            None,
        )
        if pipeline_cls is None:
            self._load_error = "openvino-genai has no WhisperPipeline/ASRPipeline"
            log.warning(self._load_error)
            return None
        try:
            log.info("Loading Whisper from %s on %s", self._model_dir, self._device)
            self._pipe = pipeline_cls(self._model_dir, self._device)
        except Exception:
            self._load_error = "Whisper pipeline failed to load"
            log.exception("Failed to load OpenVINO Whisper on %s", self._device)
            return None
        return self._pipe
