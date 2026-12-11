# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!OpenVINO export, uint8 GPU preprocess, and device selection."""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
_PAD_VALUE = 114
_NMS_IOU = 0.45
_MAX_DET = 300


def list_openvino_devices() -> list[str]:
    """!Return OpenVINO runtime device names (e.g. CPU, GPU, GPU.0)."""
    try:
        from openvino import Core

        return list(Core().available_devices)
    except Exception as exc:
        log.debug("OpenVINO device query failed: %s", exc)
        return []


def has_openvino_gpu(devices: list[str] | None = None) -> bool:
    """!True when the Intel GPU plugin is present (GPU or GPU.0)."""
    names = devices if devices is not None else list_openvino_devices()
    return any(d == "GPU" or str(d).startswith("GPU.") for d in names)


def normalize_device(device: str | None) -> str:
    """!Map detection.json device to an Ultralytics OpenVINO device string."""
    name = (device or "GPU").strip().lower()
    if name in ("gpu", "igpu", "intel_gpu", "openvino_gpu"):
        return "intel:gpu"
    if name in ("auto",):
        return "intel:gpu"
    if name in ("cpu", "openvino_cpu"):
        return "intel:cpu"
    if name.startswith("intel:"):
        return name
    return "intel:cpu"


def _class_slug(classes: list[str]) -> str:
    parts: list[str] = []
    for item in classes:
        slug = str(item).strip().lower().replace(" ", "-")
        slug = "".join(ch if ch.isalnum() or ch == "-" else "" for ch in slug)
        if slug:
            parts.append(slug)
    return "_".join(parts) or "default"


def _models_dir() -> Path:
    return Path(os.path.expanduser("~/.local/share/scenescape-handheld/models"))


def openvino_model_dir_for_pt(pt_path: str | Path, classes: list[str]) -> Path:
    """!Return the class-specific FP16 OpenVINO export directory for a .pt file."""
    stem = Path(pt_path).stem
    return _models_dir() / f"{stem}_{_class_slug(classes)}_fp16_openvino_model"


def _find_xml(model_dir: Path) -> Path | None:
    if model_dir.is_file() and model_dir.suffix == ".xml":
        return model_dir
    if not model_dir.is_dir():
        return None
    xmls = sorted(model_dir.glob("*.xml"))
    return xmls[0] if xmls else None


def ensure_openvino_export(
    pt_path: str | Path,
    *,
    classes: list[str],
    imgsz: int = 640,
) -> Path:
    """!Export *pt_path* with *classes* baked in; return the model directory."""
    pt_path = Path(pt_path)
    names = [str(c).strip() for c in classes if str(c).strip()]
    if not names:
        raise ValueError("At least one detection class is required for OpenVINO export")

    out_dir = openvino_model_dir_for_pt(pt_path, names)
    if _find_xml(out_dir) is not None:
        return out_dir

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    log.info(
        "Exporting %s to OpenVINO FP16 for Intel iGPU, classes [%s] — one-time step",
        pt_path,
        ", ".join(names),
    )
    from ultralytics import YOLO

    model = YOLO(str(pt_path))
    model.set_classes(names)
    # Ultralytics 8.4+: quantize=16 writes compress_to_fp16 IR.  half= is deprecated.
    exported = Path(model.export(format="openvino", imgsz=int(imgsz), quantize=16))
    if not exported.is_dir() or _find_xml(exported) is None:
        raise RuntimeError(f"OpenVINO export failed for {pt_path}")

    if exported.resolve() != out_dir.resolve():
        if out_dir.exists():
            shutil.rmtree(out_dir)
        shutil.move(str(exported), str(out_dir))

    return out_dir


def resolve_openvino_model_path(
    pt_path: str | Path,
    *,
    classes: list[str],
    imgsz: int = 640,
) -> str:
    """!Return path to a class-filtered OpenVINO model directory suitable for YOLO()."""
    pt_path = Path(pt_path)
    names = [str(c).strip() for c in classes if str(c).strip()]
    if not names:
        raise ValueError("At least one detection class is required")

    if pt_path.is_dir() and _find_xml(pt_path):
        return str(pt_path)
    if pt_path.suffix == ".xml":
        return str(pt_path.parent)

    cached = openvino_model_dir_for_pt(pt_path, names)
    if _find_xml(cached) is not None:
        return str(cached)

    out_dir = ensure_openvino_export(pt_path, classes=names, imgsz=imgsz)
    return str(out_dir)


def plugin_device(device: str | None, devices: list[str] | None = None) -> str:
    """!Return OpenVINO plugin name GPU or CPU for *device*."""
    if normalize_device(device) == "intel:gpu" and has_openvino_gpu(devices):
        return "GPU"
    return "CPU"


def letterbox_u8(
    bgr: np.ndarray,
    imgsz: int,
    *,
    pad_value: int = _PAD_VALUE,
    out: np.ndarray | None = None,
) -> tuple[np.ndarray, float, tuple[int, int]]:
    """!YOLO-style uint8 letterbox. Returns (canvas, gain, (pad_x, pad_y))."""
    import cv2

    h, w = int(bgr.shape[0]), int(bgr.shape[1])
    imgsz = int(imgsz)
    gain = min(imgsz / max(h, 1), imgsz / max(w, 1))
    nw, nh = int(round(w * gain)), int(round(h * gain))
    pad_x = int(round((imgsz - nw) / 2 - 0.1))
    pad_y = int(round((imgsz - nh) / 2 - 0.1))
    resized = (
        bgr
        if (nw, nh) == (w, h)
        else cv2.resize(
            bgr,
            (nw, nh),
            interpolation=cv2.INTER_LINEAR,
        )
    )
    canvas = (
        out
        if out is not None and out.shape == (imgsz, imgsz, 3)
        else np.empty(
            (imgsz, imgsz, 3),
            dtype=np.uint8,
        )
    )
    canvas.fill(int(pad_value))
    canvas[pad_y : pad_y + nh, pad_x : pad_x + nw] = resized
    return canvas, float(gain), (pad_x, pad_y)


def scale_xyxy_to_source(
    xyxy: np.ndarray,
    gain: float,
    pad: tuple[int, int],
    src_w: int,
    src_h: int,
) -> np.ndarray:
    """!Map letterbox-space xyxy boxes back onto the source image."""
    out = np.array(xyxy, dtype=np.float32, copy=True)
    if out.size == 0:
        return out.reshape(0, 4)
    pad_x, pad_y = pad
    out[:, [0, 2]] -= pad_x
    out[:, [1, 3]] -= pad_y
    scale = float(gain) if gain else 1.0
    out /= scale
    out[:, [0, 2]] = np.clip(out[:, [0, 2]], 0, src_w)
    out[:, [1, 3]] = np.clip(out[:, [1, 3]], 0, src_h)
    return out


def xywh_to_xyxy(xywh: np.ndarray) -> np.ndarray:
    out = np.empty_like(xywh, dtype=np.float32)
    out[:, 0] = xywh[:, 0] - xywh[:, 2] / 2.0
    out[:, 1] = xywh[:, 1] - xywh[:, 3] / 2.0
    out[:, 2] = xywh[:, 0] + xywh[:, 2] / 2.0
    out[:, 3] = xywh[:, 1] + xywh[:, 3] / 2.0
    return out


def _box_iou(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    x1 = np.maximum(box[0], boxes[:, 0])
    y1 = np.maximum(box[1], boxes[:, 1])
    x2 = np.minimum(box[2], boxes[:, 2])
    y2 = np.minimum(box[3], boxes[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area1 = max(0.0, float((box[2] - box[0]) * (box[3] - box[1])))
    area2 = np.clip(boxes[:, 2] - boxes[:, 0], 0, None) * np.clip(
        boxes[:, 3] - boxes[:, 1],
        0,
        None,
    )
    return inter / (area1 + area2 - inter + 1e-6)


def nms_classwise(
    xyxy: np.ndarray,
    scores: np.ndarray,
    cls_idx: np.ndarray,
    iou_thres: float = _NMS_IOU,
    max_det: int = _MAX_DET,
) -> np.ndarray:
    """!Class-aware NMS; returns indices to keep."""
    if len(xyxy) == 0:
        return np.zeros((0,), dtype=int)
    offset = cls_idx.astype(np.float32)[:, None] * 4096.0
    boxes = xyxy.astype(np.float32) + offset
    order = np.argsort(-scores)
    keep: list[int] = []
    while order.size > 0 and len(keep) < max_det:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        ious = _box_iou(boxes[i], boxes[order[1:]])
        order = order[1:][ious <= iou_thres]
    return np.asarray(keep, dtype=int)


def parse_yolo_detections(
    raw: np.ndarray,
    *,
    num_classes: int,
    conf_thres: float,
    iou_thres: float = _NMS_IOU,
    max_det: int = _MAX_DET,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """!Decode YOLO-World output to (xyxy, conf, cls) in letterbox pixels."""
    arr = np.asarray(raw, dtype=np.float32)
    empty = (
        np.zeros((0, 4), dtype=np.float32),
        np.zeros((0,), dtype=np.float32),
        np.zeros((0,), dtype=int),
    )
    if arr.ndim == 3:
        if arr.shape[-1] == 6:
            dets = arr.reshape(-1, arr.shape[-1]) if arr.shape[0] != 1 else arr[0]
            mask = dets[:, 4] > conf_thres
            dets = dets[mask]
            if dets.size == 0:
                return empty
            return dets[:, :4], dets[:, 4], dets[:, 5].astype(int)
        arr = arr[0]
    if arr.ndim != 2:
        return empty

    nc = int(num_classes)
    if arr.shape[0] >= 4 + nc and arr.shape[0] <= arr.shape[1]:
        pred = arr
    elif arr.shape[1] >= 4 + nc:
        pred = arr.T
    else:
        pred = arr

    xywh = pred[:4].T
    scores = pred[4 : 4 + nc].T
    if scores.size == 0:
        return empty
    cls_idx = scores.argmax(axis=1)
    conf = scores.max(axis=1)
    keep = conf >= float(conf_thres)
    xywh, conf, cls_idx = xywh[keep], conf[keep], cls_idx[keep]
    if xywh.size == 0:
        return empty
    xyxy = xywh_to_xyxy(xywh)
    kept = nms_classwise(xyxy, conf, cls_idx, iou_thres, max_det)
    return xyxy[kept], conf[kept], cls_idx[kept]


class Uint8CompiledModel:
    """!Compiled OpenVINO IR that accepts BGR uint8 NHWC letterbox input."""

    def __init__(self, compiled, imgsz: int, device: str):
        self.compiled = compiled
        self.imgsz = int(imgsz)
        self.device = device
        self.request = compiled.create_infer_request()
        self._letterbox = np.empty((self.imgsz, self.imgsz, 3), dtype=np.uint8)

    def execution_devices(self) -> list[str]:
        try:
            return [str(d) for d in self.compiled.get_property("EXECUTION_DEVICES")]
        except Exception:
            return [self.device]

    def infer_bgr(self, bgr: np.ndarray) -> tuple[np.ndarray, float, tuple[int, int]]:
        canvas, gain, pad = letterbox_u8(bgr, self.imgsz, out=self._letterbox)
        batched = np.ascontiguousarray(canvas).reshape(1, self.imgsz, self.imgsz, 3)
        result = self.request.infer(batched, share_inputs=True)
        raw = np.array(next(iter(result.values())))
        return raw, gain, pad


def compile_uint8_model(
    model_path: str | Path,
    device: str,
    imgsz: int,
) -> Uint8CompiledModel:
    """!Compile IR with GPU-side BGR→RGB, u8→f16, NHWC→NCHW, /255 preprocess."""
    from openvino import Core, Layout, Type
    from openvino.preprocess import ColorFormat, PrePostProcessor

    xml = _find_xml(Path(model_path))
    if xml is None:
        raise FileNotFoundError(f"OpenVINO IR not found in {model_path}")

    core = Core()
    model = core.read_model(str(xml))
    ppp = PrePostProcessor(model)
    inp = ppp.input()
    inp.tensor().set_element_type(Type.u8).set_layout(Layout("NHWC")).set_color_format(
        ColorFormat.BGR,
    )
    inp.model().set_layout(Layout("NCHW"))
    inp.preprocess().convert_color(ColorFormat.RGB).convert_element_type(Type.f16).scale(
        255.0,
    )
    model = ppp.build()

    config: dict[str, str] = {"PERFORMANCE_HINT": "LATENCY"}
    if str(device).upper().startswith("GPU"):
        config["INFERENCE_PRECISION_HINT"] = "f16"
    try:
        compiled = core.compile_model(model, device, config)
    except Exception:
        compiled = core.compile_model(model, device, {"PERFORMANCE_HINT": "LATENCY"})
    return Uint8CompiledModel(compiled, int(imgsz), device)
