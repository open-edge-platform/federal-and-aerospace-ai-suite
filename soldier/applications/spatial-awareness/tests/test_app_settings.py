# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import secrets

from handheld.app_settings import load_app_settings, save_app_settings


def test_app_settings_round_trip(tmp_path, monkeypatch):
  settings_path = tmp_path / "app_settings.json"
  monkeypatch.setattr("handheld.app_settings.APP_SETTINGS_PATH", str(settings_path))

  test_password = secrets.token_urlsafe(16)
  payload = {
    "url": "https://edge-node.example",
    "username": "admin",
    "password": test_password,
    "scene_name": "handheld-01",
    "camera_id": "handheld-01",
    "rosbridge_port": 9091,
    "detection": {
      "enabled": True,
      "confidence": 0.35,
      "prompt": "chair, person, luggage",
      "max_fps": 6.0,
    },
  }

  save_app_settings(payload)
  with open(settings_path, encoding="utf-8") as fh:
    saved = json.load(fh)

  assert saved["url"] == "https://edge-node.example"
  assert saved["password"] == test_password
  assert saved["rosbridge_port"] == 9091
  assert "mapping_url" not in saved
  assert "publish_camera_pose_hz" not in saved
  assert "max_fps" not in saved["detection"]
  assert saved["detection"]["enabled"] is True

  loaded = load_app_settings()
  assert loaded["url"] == "https://edge-node.example"
  assert loaded["detection"]["confidence"] == 0.35
  assert loaded["detection"]["prompt"] == "chair, person, luggage"
