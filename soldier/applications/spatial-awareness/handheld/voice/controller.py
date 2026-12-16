# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Mic capture and VAD segmentation for voice commands."""

from __future__ import annotations

import logging
import threading

import numpy as np
from PySide6.QtCore import QObject, Signal

from handheld.voice.transcriber import SAMPLE_RATE, OpenVinoWhisperTranscriber

log = logging.getLogger(__name__)

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

    _HAS_QT_MM = True
except ImportError:
    QAudioFormat = QAudioSource = QMediaDevices = None  # type: ignore
    _HAS_QT_MM = False

FRAME_SAMPLES = 480  # 30 ms at 16 kHz
RMS_SPEECH = 0.012
HANGOVER_FRAMES = 12  # ~360 ms of silence ends an utterance
MIN_SPEECH_FRAMES = 14  # ~420 ms
MAX_UTTERANCE_S = 8.0
MIN_UTTERANCE_S = 0.35


class VoiceController(QObject):
    """!Owns the microphone and emits transcribed utterances."""

    voiceStateChanged = Signal(str)  # idle | listening | processing | error
    utteranceReady = Signal(str)  # raw transcript (may be empty)

    def __init__(self, parent=None, transcriber: OpenVinoWhisperTranscriber | None = None):
        super().__init__(parent)
        self._transcriber = transcriber or OpenVinoWhisperTranscriber()
        self._listen = False
        self._processing = False
        self._source = None
        self._io = None
        self._pending = bytearray()
        self._chunks: list[np.ndarray] = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._in_speech = False
        self._utterance: list[np.ndarray] = []
        self._warm_started = False

    def set_listen_session(self, enabled: bool) -> None:
        """!Rail mic toggle: continuously listen with VAD while enabled."""
        enabled = bool(enabled)
        if enabled == self._listen:
            return
        self._listen = enabled
        if enabled:
            self._reset_vad()
            self._start_capture()
            self._warmup_async()
            self.voiceStateChanged.emit("listening")
            return
        self._flush_vad(force=False)
        self._stop_capture()
        if not self._processing:
            self.voiceStateChanged.emit("idle")

    def shutdown(self) -> None:
        self._listen = False
        self._stop_capture()

    def _warmup_async(self) -> None:
        if self._warm_started:
            return
        self._warm_started = True

        def _run():
            ok = self._transcriber.warmup()
            if not ok:
                log.warning("Voice transcriber warmup failed")

        threading.Thread(target=_run, daemon=True, name="voice-warmup").start()

    def _start_capture(self) -> None:
        if self._source is not None:
            return
        if not _HAS_QT_MM:
            log.error("PySide6 QtMultimedia is not available — cannot capture microphone")
            self.voiceStateChanged.emit("error")
            return
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            log.error("No default audio input device")
            self.voiceStateChanged.emit("error")
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(SAMPLE_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        preferred = device.preferredFormat()
        if not device.isFormatSupported(fmt):
            log.warning(
                "16 kHz int16 mono not listed as supported (preferred %s Hz) — trying anyway",
                preferred.sampleRate(),
            )
        try:
            self._source = QAudioSource(device, fmt, self)
            self._io = self._source.start()
        except Exception:
            log.exception("Failed to start QAudioSource")
            self._source = None
            self._io = None
            self.voiceStateChanged.emit("error")
            return
        if self._io is None:
            log.error("QAudioSource.start() returned no IO device")
            self._stop_capture()
            self.voiceStateChanged.emit("error")
            return
        self._pending = bytearray()
        self._chunks = []
        self._io.readyRead.connect(self._on_audio)
        log.info("Voice capture started (%s)", device.description())

    def _stop_capture(self) -> None:
        if self._io is not None:
            try:
                self._io.readyRead.disconnect(self._on_audio)
            except Exception:
                pass
            self._io = None
        if self._source is not None:
            try:
                self._source.stop()
            except Exception:
                pass
            self._source.deleteLater()
            self._source = None
        self._pending = bytearray()
        self._chunks = []
        self._reset_vad()

    def _on_audio(self) -> None:
        if self._io is None or not self._listen:
            return
        raw = bytes(self._io.readAll())
        if not raw:
            return
        self._pending.extend(raw)
        leftover = len(self._pending) % 2
        usable = len(self._pending) - leftover
        if usable <= 0:
            return
        block = bytes(self._pending[:usable])
        if leftover:
            self._pending[:] = self._pending[usable:]
        else:
            self._pending.clear()
        samples = np.frombuffer(block, dtype="<i2").astype(np.float32) / 32768.0
        self._vad_push(samples)

    def _vad_push(self, samples: np.ndarray) -> None:
        self._chunks.append(samples)
        buf = self._concat(self._chunks)
        self._chunks = []
        offset = 0
        while offset + FRAME_SAMPLES <= buf.size:
            frame = buf[offset : offset + FRAME_SAMPLES]
            offset += FRAME_SAMPLES
            rms = float(np.sqrt(np.mean(frame * frame))) if frame.size else 0.0
            speech = rms >= RMS_SPEECH
            if speech:
                if not self._in_speech:
                    self._in_speech = True
                    self._speech_frames = 0
                    self._utterance = []
                self._speech_frames += 1
                self._silence_frames = 0
                self._utterance.append(frame)
                if self._speech_frames * FRAME_SAMPLES / SAMPLE_RATE >= MAX_UTTERANCE_S:
                    self._flush_vad(force=True)
            elif self._in_speech:
                self._silence_frames += 1
                self._utterance.append(frame)
                if self._silence_frames >= HANGOVER_FRAMES:
                    self._flush_vad(force=True)
        if offset < buf.size:
            self._chunks.append(buf[offset:])

    def _flush_vad(self, force: bool) -> None:
        if not self._in_speech:
            self._utterance = []
            return
        frames = self._speech_frames
        audio = self._concat(self._utterance)
        self._reset_vad()
        if force and frames >= MIN_SPEECH_FRAMES and audio.size:
            self._commit(audio)

    def _reset_vad(self) -> None:
        self._in_speech = False
        self._speech_frames = 0
        self._silence_frames = 0
        self._utterance = []

    def _concat(self, chunks: list[np.ndarray]) -> np.ndarray:
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        if len(chunks) == 1:
            return chunks[0]
        return np.concatenate(chunks)

    def _commit(self, audio: np.ndarray) -> None:
        if self._processing:
            log.info("Voice: dropping utterance — already processing")
            return
        if audio.size < int(SAMPLE_RATE * MIN_UTTERANCE_S):
            return
        self._processing = True
        self.voiceStateChanged.emit("processing")

        def _run():
            try:
                text = self._transcriber.transcribe(audio, SAMPLE_RATE)
            except Exception:
                log.exception("Voice transcription failed")
                text = ""
            self.utteranceReady.emit(text or "")
            self._processing = False
            self.voiceStateChanged.emit("listening" if self._listen else "idle")

        threading.Thread(target=_run, daemon=True, name="voice-asr").start()
