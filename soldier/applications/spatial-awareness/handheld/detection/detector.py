# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Open-vocabulary detector — OpenVINO on Intel iGPU/CPU (no CUDA)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from handheld.detection.openvino_runtime import (
    Uint8CompiledModel,
    compile_uint8_model,
    list_openvino_devices,
    normalize_device,
    parse_yolo_detections,
    plugin_device,
    resolve_openvino_model_path,
    scale_xyxy_to_source,
)
from handheld.detection.payload import Detection

log = logging.getLogger(__name__)


def _as_numpy(tensor) -> np.ndarray:
    if tensor is None:
        return np.zeros((0,))
    if hasattr(tensor, "cpu"):
        tensor = tensor.cpu()
    return np.asarray(tensor)


def _openvino_execution_devices(model) -> list[str]:
    try:
        compiled = model.predictor.model.ov_compiled_model
        return [str(d) for d in compiled.get_property("EXECUTION_DEVICES")]
    except Exception:
        return []


@dataclass
class DetectorConfig:
    model: str
    model_path: str | None
    device: str
    confidence: float
    imgsz: int
    classes: list[str]


class OpenVocabularyDetector:
    """!YOLO-World-v2 via OpenVINO (Intel GPU/CPU). PyTorch .pt is export-only."""

    def __init__(self, cfg: DetectorConfig):
        self._cfg = cfg
        self._classes = list(cfg.classes)
        self._model = None
        self._ov: Uint8CompiledModel | None = None
        self._predict_device: str | None = None
        self._ov_path: str | None = None
        self._load_model()

    @property
    def classes(self) -> list[str]:
        return list(self._classes)

    def set_classes(self, classes: list[str]) -> None:
        names = [str(c).strip() for c in classes if str(c).strip()]
        if not names:
            return
        if names == self._classes:
            return
        self._classes = names
        # OpenVINO exports bake class prompts in at export time — reload via worker.
        log.info("Detection classes changed to [%s] — model reload required", ", ".join(names))

    def _allowed_classes(self) -> set[str]:
        return {c.strip().lower() for c in self._classes if c.strip()}

    def _resolve_pt_path(self) -> str:
        from handheld.detection.config import resolve_model_path

        return resolve_model_path(
            {
                "model": self._cfg.model,
                "model_path": self._cfg.model_path,
            }
        )

    def _compile_uint8(self, ov_path: str, device: str) -> Uint8CompiledModel:
        compiled = compile_uint8_model(ov_path, device, int(self._cfg.imgsz))
        dummy = np.zeros((int(self._cfg.imgsz), int(self._cfg.imgsz), 3), dtype=np.uint8)
        compiled.infer_bgr(dummy)
        return compiled

    def _load_ultralytics_fallback(self, ov_path: str, predict_device: str, want_gpu: bool) -> None:
        from ultralytics import YOLO

        self._model = YOLO(ov_path)
        self._predict_device = predict_device
        dummy = np.zeros((int(self._cfg.imgsz), int(self._cfg.imgsz), 3), dtype=np.uint8)
        try:
            self._model.predict(
                source=dummy,
                imgsz=int(self._cfg.imgsz),
                device=predict_device,
                quantize=16,
                verbose=False,
            )
        except Exception as exc:
            if want_gpu:
                log.warning("OpenVINO GPU warmup failed (%s) — using CPU", exc)
                predict_device = "intel:cpu"
                self._predict_device = predict_device
                self._model.predict(
                    source=dummy,
                    imgsz=int(self._cfg.imgsz),
                    device=predict_device,
                    quantize=16,
                    verbose=False,
                )
            else:
                raise
        exec_devs = _openvino_execution_devices(self._model)
        log.info(
            "Detection OpenVINO (Ultralytics) ready on %s (requested %s, FP16)",
            ", ".join(exec_devs) or predict_device,
            predict_device,
        )
        loaded = [str(v) for v in (self._model.names or {}).values()]
        if loaded != self._classes:
            log.warning(
                "OpenVINO model classes %s do not match config %s",
                loaded,
                self._classes,
            )

    def _load_model(self) -> None:
        ov_devices = list_openvino_devices()
        predict_device = normalize_device(self._cfg.device)
        want_gpu = predict_device == "intel:gpu"
        ov_plugin = plugin_device(self._cfg.device, ov_devices)

        if want_gpu and ov_plugin != "GPU":
            log.warning(
                "OpenVINO GPU not available (devices=%s) — using CPU",
                ", ".join(ov_devices) or "none",
            )
            predict_device = "intel:cpu"
            want_gpu = False

        pt_path = self._resolve_pt_path()
        try:
            ov_path = resolve_openvino_model_path(
                pt_path,
                classes=self._classes,
                imgsz=self._cfg.imgsz,
            )
        except Exception as exc:
            raise RuntimeError(f"OpenVINO model prepare failed: {exc}") from exc
        self._ov_path = ov_path

        log.info(
            "Loading detection model: %s (OpenVINO uint8 %s, devices=%s, classes=%s)",
            ov_path,
            ov_plugin,
            ", ".join(ov_devices) or "unknown",
            ", ".join(self._classes),
        )

        try:
            self._ov = self._compile_uint8(ov_path, ov_plugin)
        except Exception as exc:
            if ov_plugin == "GPU":
                log.warning("OpenVINO GPU uint8 compile failed (%s) — trying CPU", exc)
                try:
                    self._ov = self._compile_uint8(ov_path, "CPU")
                except Exception as cpu_exc:
                    log.warning(
                        "OpenVINO uint8 compile failed (%s) — Ultralytics fallback",
                        cpu_exc,
                    )
                    self._ov = None
            else:
                log.warning("OpenVINO uint8 compile failed (%s) — Ultralytics fallback", exc)
                self._ov = None

        if self._ov is not None:
            log.info(
                "Detection OpenVINO ready on %s (uint8 NHWC, FP16 preprocess)",
                ", ".join(self._ov.execution_devices()) or self._ov.device,
            )
            return

        try:
            import ultralytics  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(
                "ultralytics import failed: "
                f"{exc}. Ensure dependencies are installed in the app venv."
            ) from exc
        self._load_ultralytics_fallback(ov_path, predict_device, want_gpu)

    def _detections_from_xyxy(
        self,
        xyxy: np.ndarray,
        conf: np.ndarray,
        cls_idx: np.ndarray,
        names: dict | None = None,
    ) -> list[Detection]:
        allowed = self._allowed_classes()
        names = names or {}
        out: list[Detection] = []
        for i in range(len(xyxy)):
            idx = int(cls_idx[i])
            if idx < len(self._classes):
                category = self._classes[idx]
            else:
                category = str(names.get(idx, ""))
            if category.strip().lower() not in allowed:
                continue
            x1, y1, x2, y2 = xyxy[i]
            out.append(
                Detection(
                    category=str(category),
                    confidence=float(conf[i]),
                    x=float(x1),
                    y=float(y1),
                    width=float(max(0.0, x2 - x1)),
                    height=float(max(0.0, y2 - y1)),
                )
            )
        return out

    def _detect_uint8(self, bgr: np.ndarray) -> list[Detection]:
        assert self._ov is not None
        raw, gain, pad = self._ov.infer_bgr(bgr)
        xyxy, conf, cls_idx = parse_yolo_detections(
            raw,
            num_classes=len(self._classes),
            conf_thres=float(self._cfg.confidence),
        )
        if len(xyxy) == 0:
            return []
        src_h, src_w = int(bgr.shape[0]), int(bgr.shape[1])
        xyxy = scale_xyxy_to_source(xyxy, gain, pad, src_w, src_h)
        return self._detections_from_xyxy(xyxy, conf, cls_idx)

    def detect(self, bgr: np.ndarray) -> list[Detection]:
        """!Run inference on a BGR uint8 image."""
        if self._ov is not None:
            try:
                return self._detect_uint8(bgr)
            except Exception as exc:
                if self._ov.device.upper().startswith("GPU") and self._ov_path:
                    log.warning("Detection GPU uint8 inference failed (%s) — compiling CPU", exc)
                    try:
                        self._ov = self._compile_uint8(self._ov_path, "CPU")
                        return self._detect_uint8(bgr)
                    except Exception as cpu_exc:
                        log.warning("Detection uint8 CPU fallback failed: %s", cpu_exc)
                        self._ov = None
                else:
                    log.warning("Detection uint8 inference failed: %s", exc)
                    return []

        if self._model is None:
            if self._ov_path:
                try:
                    self._load_ultralytics_fallback(
                        self._ov_path,
                        self._predict_device or "intel:cpu",
                        want_gpu=False,
                    )
                except Exception as exc:
                    log.warning("Detection Ultralytics fallback failed: %s", exc)
                    return []
            if self._model is None:
                return []

        kwargs = {
            "source": bgr,
            "imgsz": int(self._cfg.imgsz),
            "conf": float(self._cfg.confidence),
            "verbose": False,
            "quantize": 16,
        }
        if self._predict_device:
            kwargs["device"] = self._predict_device

        try:
            results = self._model.predict(**kwargs)
        except Exception as exc:
            if self._predict_device == "intel:gpu":
                log.warning("Detection GPU inference failed (%s) — falling back to CPU", exc)
                self._predict_device = "intel:cpu"
                kwargs["device"] = "intel:cpu"
                try:
                    results = self._model.predict(**kwargs)
                except Exception as cpu_exc:
                    log.warning("Detection inference failed: %s", cpu_exc)
                    return []
            else:
                log.warning("Detection inference failed: %s", exc)
                return []

        if not results:
            return []

        result = results[0]
        boxes = getattr(result, "boxes", None)
        if boxes is None or len(boxes) == 0:
            return []

        return self._detections_from_xyxy(
            _as_numpy(boxes.xyxy),
            _as_numpy(boxes.conf),
            _as_numpy(boxes.cls).astype(int),
            names=result.names or {},
        )
