# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Handheld detection configuration (class prompts, model, publish rate)."""

import json
import logging
import os

from handheld.app_settings import load_app_settings, save_app_settings
from handheld.map_manager.config import DATA_ROOT
from handheld.sensor_agent.mqtt_agent import _broker_from_rest_url
from handheld.tls_util import skip_tls_verify

log = logging.getLogger(__name__)

DETECTION_CONFIG = os.path.join(DATA_ROOT, "detection.json")
MODELS_DIR = os.path.join(DATA_ROOT, "models")

DEFAULT_DETECTION_CONFIG = {
    "enabled": False,
    "camera_id": "handheld-01",
    "prompt": "person, chair",
    "classes": [
        "person",
        "chair",
    ],
    "model": "yolov8s-worldv2.pt",
    "model_path": None,
    "device": "GPU",
    "confidence": 0.25,
    "imgsz": 640,
    "publish_mqtt": True,
    "publish_empty_results": True,
    "require_slam_quality": False,
    "hold_last_pose": True,
    "ttl_s": 5.0,
    "color_topic": "/camera/camera/color/image_raw",
    "ranging": {
        "inset_frac": 0.12,
        "smooth_ksize": 5,
        "closest_percentile": 10.0,
        "min_valid_pixels": 12,
    },
    "mqtt": {
        "broker_host": None,
        "broker_port": 443,
        "transport": "websockets",
        "websocket_path": "/mqtt",
    },
}


def _merge_defaults(cfg: dict) -> dict:
    out = dict(DEFAULT_DETECTION_CONFIG)
    out.update(cfg)
    mqtt = dict(DEFAULT_DETECTION_CONFIG["mqtt"])
    mqtt.update(cfg.get("mqtt") or {})
    if mqtt.get("transport") == "tcp" and not (cfg.get("mqtt") or {}).get("broker_port"):
        mqtt["broker_port"] = 1883
    out["mqtt"] = mqtt
    ranging = dict(DEFAULT_DETECTION_CONFIG["ranging"])
    ranging.update(cfg.get("ranging") or {})
    out["ranging"] = ranging
    return out


def _normalize_classes(classes) -> list[str]:
    if not classes:
        return list(DEFAULT_DETECTION_CONFIG["classes"])
    out: list[str] = []
    for item in classes:
        name = str(item).strip()
        if name and name not in out:
            out.append(name)
    return out or list(DEFAULT_DETECTION_CONFIG["classes"])


def _parse_prompt_text(value) -> list[str]:
    if value is None:
        return list(DEFAULT_DETECTION_CONFIG["classes"])
    if isinstance(value, str):
        prompt = value
    elif isinstance(value, (list, tuple, set)):
        prompt = ", ".join(str(v) for v in value)
    else:
        prompt = str(value)

    items = [part.strip() for part in str(prompt).replace(";", ",").split(",")]
    classes = [item for item in items if item]
    if not classes:
        return list(DEFAULT_DETECTION_CONFIG["classes"])
    return _normalize_classes(classes)


def _load_scenescape_url() -> str | None:
    return load_app_settings().get("url") or None


def _load_scenescape_tls_defaults() -> dict:
    """!Return URL and TLS defaults from App Settings."""
    cfg = load_app_settings()
    return {key: cfg[key] for key in ("url", "skip_tls", "ca_cert") if key in cfg}


def resolve_mqtt_options(cfg: dict) -> dict:
    mqtt = cfg.get("mqtt") or {}
    transport = mqtt.get("transport") or "websockets"
    if transport not in ("tcp", "websockets"):
        raise ValueError("MQTT transport must be tcp or websockets")
    path = mqtt.get("websocket_path") or "/mqtt"
    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError("MQTT WebSocket path must start with /")
    return {"transport": transport, "websocket_path": path}


def resolve_mqtt_settings(cfg: dict) -> tuple[str | None, int, str | bool | None]:
    """!Return (broker_host, broker_port, tls_mode) for detection publish.

    *tls_mode* is ``False`` for EN-style insecure TLS (encrypted, unverified),
    a CA path string when verifying, or ``None`` for plain MQTT (unusual).
    """
    mqtt = cfg.get("mqtt") or {}
    options = resolve_mqtt_options(cfg)
    host = mqtt.get("broker_host")
    port = int(mqtt.get("broker_port") or (443 if options["transport"] == "websockets" else 1883))
    # Older saved configurations contain 1883 without an explicit TCP selection.
    if options["transport"] == "websockets" and port == 1883:
        port = 443

    tls_cfg = dict(_load_scenescape_tls_defaults())
    tls_cfg.update({k: v for k, v in mqtt.items() if k in ("skip_tls", "ca_cert")})

    if not host:
        from handheld.map_manager.scenescape_config import load_scenescape_config

        scene_cfg = load_scenescape_config() or {}
        rest_url = scene_cfg.get("url") or tls_cfg.get("url") or _load_scenescape_url()
        if scene_cfg.get("skip_tls") is not None:
            tls_cfg["skip_tls"] = scene_cfg["skip_tls"]
        if scene_cfg.get("ca_cert"):
            tls_cfg["ca_cert"] = scene_cfg["ca_cert"]
        if rest_url:
            host, _ = _broker_from_rest_url(rest_url, port)

    if host in ("localhost", "localhost.localdomain"):
        host = "127.0.0.1"

    if options["transport"] == "websockets":
        return host, port, False

    if skip_tls_verify(tls_cfg, f"mqtt://{host}"):
        return host, port, False

    raw_ca = tls_cfg.get("ca_cert")
    if raw_ca:
        path = os.path.expanduser(str(raw_ca))
        return host, port, path if os.path.isfile(path) else False

    if host in ("127.0.0.1", "::1"):
        return host, port, False

    return host, port, None


def resolve_model_path(cfg: dict) -> str:
    """!Return an on-disk model path, or the Ultralytics model name for auto-download."""
    raw_path = cfg.get("model_path")
    if raw_path:
        expanded = os.path.expanduser(str(raw_path))
        if os.path.isfile(expanded):
            return expanded

    name = os.path.basename(str(cfg.get("model") or "yolov8s-worldv2.pt"))
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    for candidate in (
        os.path.join(MODELS_DIR, name),
        os.path.join(repo_root, name),
    ):
        if os.path.isfile(candidate):
            return candidate
    return name


def load_detection_config() -> dict:
    """!Load the detection settings from the app settings store, with legacy file fallback."""
    os.makedirs(DATA_ROOT, exist_ok=True)
    app_cfg = load_app_settings()
    raw = app_cfg.get("detection") if isinstance(app_cfg.get("detection"), dict) else {}
    if raw:
        cfg = _merge_defaults(raw)
    else:
        if not os.path.isfile(DETECTION_CONFIG):
            save_detection_config(DEFAULT_DETECTION_CONFIG)
            log.info("Created detection config template at %s", DETECTION_CONFIG)
            raw = dict(DEFAULT_DETECTION_CONFIG)
        else:
            try:
                with open(DETECTION_CONFIG, encoding="utf-8") as fh:
                    raw = json.load(fh)
            except Exception as exc:
                log.warning("detection.json load failed (%s) — using defaults", exc)
                raw = dict(DEFAULT_DETECTION_CONFIG)
        cfg = _merge_defaults(raw)

    prompt = cfg.get("prompt")
    if prompt is not None:
        cfg["classes"] = _parse_prompt_text(prompt)
    else:
        cfg["classes"] = _normalize_classes(cfg.get("classes"))
    cfg["prompt"] = ", ".join(cfg["classes"])
    cfg.pop("max_fps", None)
    cfg["model_path"] = resolve_model_path(cfg)
    return cfg


def save_detection_config(cfg: dict) -> None:
    """!Persist detection settings to the unified app settings store."""
    os.makedirs(DATA_ROOT, exist_ok=True)
    out = _merge_defaults(cfg)
    prompt = out.get("prompt")
    if prompt is not None:
        out["classes"] = _parse_prompt_text(prompt)
    else:
        out["classes"] = _normalize_classes(out.get("classes"))
    out["prompt"] = ", ".join(out["classes"])
    out.pop("max_fps", None)
    app_cfg = load_app_settings()
    app_cfg["detection"] = dict(out)
    save_app_settings(app_cfg)
    with open(DETECTION_CONFIG, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")


def config_mtime() -> float | None:
    """!Return detection.json mtime, or None when absent."""
    if not os.path.isfile(DETECTION_CONFIG):
        return None
    return os.path.getmtime(DETECTION_CONFIG)
