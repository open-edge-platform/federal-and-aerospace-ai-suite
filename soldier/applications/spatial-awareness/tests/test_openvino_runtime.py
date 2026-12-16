# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import sys
import types
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load():
  name = "openvino_runtime_under_test"
  if name in sys.modules:
    return sys.modules[name]
  path = _ROOT / "handheld" / "detection" / "openvino_runtime.py"
  spec = importlib.util.spec_from_file_location(name, path)
  mod = importlib.util.module_from_spec(spec)
  sys.modules[name] = mod
  spec.loader.exec_module(mod)
  return mod


ov = _load()


def test_normalize_device_prefers_intel_gpu():
  assert ov.normalize_device("GPU") == "intel:gpu"
  assert ov.normalize_device("igpu") == "intel:gpu"
  assert ov.normalize_device("auto") == "intel:gpu"
  assert ov.normalize_device("CPU") == "intel:cpu"


def test_plugin_device_uses_gpu_when_present():
  assert ov.plugin_device("GPU", ["CPU", "GPU.0"]) == "GPU"
  assert ov.plugin_device("GPU", ["CPU"]) == "CPU"
  assert ov.plugin_device("CPU", ["GPU"]) == "CPU"


def test_has_openvino_gpu_accepts_numbered_devices():
  assert ov.has_openvino_gpu(["CPU", "GPU.0"]) is True
  assert ov.has_openvino_gpu(["GPU"]) is True
  assert ov.has_openvino_gpu(["CPU"]) is False
  assert ov.has_openvino_gpu([]) is False


def test_openvino_cache_dir_is_fp16_specific(tmp_path, monkeypatch):
  monkeypatch.setattr(ov, "_models_dir", lambda: tmp_path)
  path = ov.openvino_model_dir_for_pt("yolov8s-worldv2.pt", ["person", "chair"])
  assert path.name.endswith("_fp16_openvino_model")
  assert "person" in path.name
  assert "chair" in path.name


def test_ensure_openvino_export_requests_fp16(tmp_path, monkeypatch):
  pt = tmp_path / "yolov8s-worldv2.pt"
  pt.write_bytes(b"fake")
  exported = tmp_path / "exported"
  exported.mkdir()
  (exported / "model.xml").write_text("<net/>")

  calls = {}

  class _YOLO:
    def __init__(self, path):
      calls["path"] = path

    def set_classes(self, names):
      calls["classes"] = names

    def export(self, **kwargs):
      calls["export"] = kwargs
      return str(exported)

  fake_ultra = types.ModuleType("ultralytics")
  fake_ultra.YOLO = _YOLO
  monkeypatch.setitem(sys.modules, "ultralytics", fake_ultra)
  monkeypatch.setattr(ov, "_models_dir", lambda: tmp_path / "models")

  out = ov.ensure_openvino_export(pt, classes=["person"], imgsz=640)
  assert calls["export"]["format"] == "openvino"
  assert calls["export"]["quantize"] == 16
  assert calls["export"]["imgsz"] == 640
  assert (Path(out) / "model.xml").is_file()


def test_letterbox_u8_pads_480p_to_square():
  import pytest
  pytest.importorskip("cv2")
  import numpy as np

  img = np.full((480, 640, 3), 20, dtype=np.uint8)
  img[100:180, 200:360] = 200
  canvas, gain, (pad_x, pad_y) = ov.letterbox_u8(img, 640)
  assert canvas.shape == (640, 640, 3)
  assert canvas.dtype == np.uint8
  assert abs(gain - 1.0) < 1e-6
  assert pad_x == 0
  assert pad_y == 80
  assert int(canvas[0, 0, 0]) == 114
  np.testing.assert_array_equal(canvas[180, 280], img[100, 200])


def test_scale_xyxy_undoes_letterbox_padding():
  import numpy as np

  xyxy = np.array([[200.0, 180.0, 360.0, 260.0]], dtype=np.float32)
  out = ov.scale_xyxy_to_source(xyxy, 1.0, (0, 80), 640, 480)
  np.testing.assert_allclose(out, [[200.0, 100.0, 360.0, 180.0]], atol=0.5)


def test_parse_yolo_detections_keeps_confident_box():
  import numpy as np

  raw = np.zeros((1, 6, 2), dtype=np.float32)
  raw[0, :, 0] = [320.0, 320.0, 40.0, 40.0, 0.91, 0.05]
  raw[0, :, 1] = [80.0, 80.0, 10.0, 10.0, 0.02, 0.01]
  xyxy, conf, cls_idx = ov.parse_yolo_detections(
    raw, num_classes=2, conf_thres=0.25,
  )
  assert len(xyxy) == 1
  assert int(cls_idx[0]) == 0
  assert float(conf[0]) > 0.8
  np.testing.assert_allclose(xyxy[0], [300.0, 300.0, 340.0, 340.0], atol=0.5)
