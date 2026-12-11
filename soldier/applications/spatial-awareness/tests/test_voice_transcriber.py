# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from handheld.voice.transcriber import _whisper_generate, model_available


class _Pipe:
  def __init__(self):
    self.kwargs = None

  def generate(self, samples, **kwargs):
    self.kwargs = kwargs
    if "language" in kwargs or "task" in kwargs:
      raise RuntimeError("Cannot specify multilingual options for not multilingual model")
    return "start localization"


def test_whisper_generate_omits_multilingual_options():
  pipe = _Pipe()
  assert _whisper_generate(pipe, [0.0]) == "start localization"
  assert "language" not in pipe.kwargs
  assert "task" not in pipe.kwargs


def test_model_available_requires_config_and_xml(tmp_path):
  missing = tmp_path / "whisper"
  assert model_available(str(missing)) is False

  missing.mkdir()
  (missing / "config.json").write_text("{}", encoding="utf-8")
  assert model_available(str(missing)) is False

  (missing / "openvino_encoder_model.xml").write_text("<net/>", encoding="utf-8")
  assert model_available(str(missing)) is True
