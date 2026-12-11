# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!GLB mesh uploads must use a size-based write timeout, not the 120s cap."""

import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _ensure_pkg(name: str, path: Path):
  if name not in sys.modules:
    pkg = types.ModuleType(name)
    pkg.__path__ = [str(path)]
    pkg.__package__ = name
    sys.modules[name] = pkg
  return sys.modules[name]


def _load_scene_client():
  existing = sys.modules.get("handheld.sensor_agent.scene_client")
  if existing is not None and getattr(existing, "__file__", None):
    return existing
  _ensure_pkg("handheld", _ROOT / "handheld")
  _ensure_pkg("handheld.sensor_agent", _ROOT / "handheld" / "sensor_agent")
  path = _ROOT / "handheld" / "sensor_agent" / "scene_client.py"
  spec = importlib.util.spec_from_file_location("handheld.sensor_agent.scene_client", path)
  mod = importlib.util.module_from_spec(spec)
  sys.modules[spec.name] = mod
  spec.loader.exec_module(mod)
  return mod


scene_client = _load_scene_client()


@pytest.mark.parametrize("transform", [None, {
  "translation": [1.0, -2.0, 3.0],
  "rotation": [10.0, 20.0, 30.0],
  "scale": [1.5, 2.0, 0.5],
}])
@pytest.mark.parametrize("create", [False, True])
def test_mesh_upload_sends_placement_atomically(tmp_path, monkeypatch, transform, create):
  glb = tmp_path / "staged.glb"
  glb.write_bytes(b"glb")
  client = scene_client.SceneClient("https://example.invalid", ca_cert=False)
  calls = []

  class Response:
    status_code = 201 if create else 200
    text = ""

    def json(self):
      return {"uid": "scene-1"}

  def request(method, url, **kwargs):
    calls.append(kwargs)
    return Response()

  monkeypatch.setattr(client, "_request_multipart", request)
  monkeypatch.setattr(client, "get_scene", lambda uid: {"map": "old.glb"})
  monkeypatch.setattr(client, "_stage_upload_glb", lambda path: (str(glb), "map.glb"))
  monkeypatch.setattr(client._session, "post", lambda *args, **kwargs: pytest.fail("No placement follow-up"))
  if create:
    client.create_scene_with_map("scene", str(glb), mesh_transform=transform)
  else:
    client.upload_map("scene-1", str(glb), mesh_transform=transform)
  assert len(calls) == 1
  fields = dict(calls[0]["fields"])
  assert "skip_auto_align" not in fields
  expected = transform or {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]}
  for component, values in expected.items():
    assert json.loads(fields[f"mesh_{component}"]) == values


@pytest.mark.parametrize("transform", [
  {"rotation": [1, 2]},
  {"translation": [True, 0, 0]},
  {"scale": [float("nan"), 1, 1]},
  {"unknown": [0, 0, 0]},
])
def test_invalid_mesh_placement_is_rejected(transform):
  with pytest.raises(ValueError):
    scene_client.SceneClient._mesh_upload_fields("staged.glb", transform)


@pytest.mark.parametrize("legacy_error", [
  {"source": ["Unknown field."], "map_contributor": ["Unknown field."]},
  {"mesh_translation": "Must be a list of exactly 3 numeric values [x, y, z]."},
])
@pytest.mark.parametrize("create", [False, True])
def test_legacy_manager_gets_glb_alone_then_json_placement(tmp_path, monkeypatch, legacy_error, create):
  glb = tmp_path / "staged.glb"
  glb.write_bytes(b"glb")
  client = scene_client.SceneClient("https://example.invalid", ca_cert=False)
  calls = []
  placements = []

  class Response:
    def __init__(self, status_code, body):
      self.status_code = status_code
      self._body = body
      self.text = json.dumps(body)

    def json(self):
      return self._body

  def request(method, url, **kwargs):
    calls.append(kwargs)
    if len(calls) == 1:
      return Response(400, legacy_error)
    return Response(201 if create else 200, {"uid": "scene-1"})

  def post(url, json=None, timeout=None):
    placements.append((url, json))
    return Response(200, {"uid": "scene-1"})

  monkeypatch.setattr(client, "_request_multipart", request)
  monkeypatch.setattr(client, "get_scene", lambda uid: {"map": "old.glb"})
  monkeypatch.setattr(client, "_stage_upload_glb", lambda path: (str(glb), "map.glb"))
  monkeypatch.setattr(client._session, "post", post)
  transform = {"rotation": [0.0, 0.0, 90.0], "translation": [1.0, 2.0, 0.0]}
  if create:
    client.create_scene_with_map("scene", str(glb), mesh_transform=transform)
  else:
    client.upload_map("scene-1", str(glb), mesh_transform=transform,
                      map_contributor="cam", source="rtabmap")

  assert len(calls) == 2
  retry = dict(calls[1]["fields"])
  assert not any(k.startswith("mesh_") for k in retry)
  assert "source" not in retry and "map_contributor" not in retry
  assert retry["map_type"] == "map_upload"
  assert len(placements) == 1
  url, payload = placements[0]
  assert url.endswith("/api/v1/scene/scene-1")
  assert payload["mesh_rotation"] == [0.0, 0.0, 90.0]
  assert payload["mesh_translation"] == [1.0, 2.0, 0.0]
  assert len(payload["mesh_scale"]) == 3


def test_non_legacy_400_is_not_retried(tmp_path, monkeypatch):
  glb = tmp_path / "staged.glb"
  glb.write_bytes(b"glb")
  client = scene_client.SceneClient("https://example.invalid", ca_cert=False)
  calls = []

  class Response:
    status_code = 400
    text = '{"name": ["This field is required."]}'

    def json(self):
      return {"name": ["This field is required."]}

  def request(method, url, **kwargs):
    calls.append(kwargs)
    return Response()

  monkeypatch.setattr(client, "_request_multipart", request)
  monkeypatch.setattr(client, "get_scene", lambda uid: {"map": "old.glb"})
  monkeypatch.setattr(client, "_stage_upload_glb", lambda path: (str(glb), "map.glb"))
  monkeypatch.setattr(client._session, "post", lambda *a, **k: pytest.fail("No placement"))
  with pytest.raises(RuntimeError, match="GLB upload failed \\(400\\)"):
    client.upload_map("scene-1", str(glb))
  assert len(calls) == 1


def test_glb_create_uses_size_based_timeout(tmp_path, monkeypatch):
  monkeypatch.delenv("SCENESCAPE_UPLOAD_TIMEOUT_S", raising=False)
  monkeypatch.delenv("SCENESCAPE_HTTP_TIMEOUT_S", raising=False)

  glb = tmp_path / "baseline.glb"
  glb.write_bytes(b"glb")
  real_getsize = os.path.getsize
  monkeypatch.setattr(
    os.path,
    "getsize",
    lambda path: 80 * 1024 * 1024 if path == str(glb) else real_getsize(path),
  )
  captured = {}

  class _Resp:
    status_code = 201
    text = ""

    def json(self):
      return {"uid": "scene-1"}

  client = scene_client.SceneClient("https://example.invalid", ca_cert=False)

  def _request(method, url, **kwargs):
    captured["method"] = method
    captured["url"] = url
    captured["timeout"] = kwargs.get("timeout")
    return _Resp()

  client._session.request = _request
  uid = client._create_scene_with_map("handheld-01", str(glb), "baseline.glb")

  timeout = captured["timeout"]
  assert uid == "scene-1"
  assert captured["method"] == "POST"
  # urllib3 uses connect timeout during SSL send; a (12, N) tuple still
  # kills a large write after 12s. Uploads must pass one budget.
  assert isinstance(timeout, (int, float))
  assert timeout >= 220


def test_upload_timeout_is_a_single_budget_not_connect_read_tuple(tmp_path, monkeypatch):
  monkeypatch.delenv("SCENESCAPE_UPLOAD_TIMEOUT_S", raising=False)
  monkeypatch.delenv("SCENESCAPE_HTTP_TIMEOUT_S", raising=False)
  glb = tmp_path / "baseline.glb"
  glb.write_bytes(b"glb")
  real_getsize = os.path.getsize
  monkeypatch.setattr(
    os.path,
    "getsize",
    lambda path: 80 * 1024 * 1024 if path == str(glb) else real_getsize(path),
  )
  client = scene_client.SceneClient("https://example.invalid", ca_cert=False)
  timeout = client._upload_request_timeout(str(glb))
  assert isinstance(timeout, float)
  assert timeout >= 220
  # A (connect, read) tuple would still apply 12s to the SSL write.
  assert not isinstance(timeout, tuple)


def test_mapping_bundle_upload_uses_size_based_scalar_timeout(tmp_path, monkeypatch):
  monkeypatch.delenv("SCENESCAPE_UPLOAD_TIMEOUT_S", raising=False)
  monkeypatch.delenv("SCENESCAPE_HTTP_TIMEOUT_S", raising=False)
  bundle = tmp_path / "mapping.zip"
  bundle.write_bytes(b"zip")
  real_getsize = os.path.getsize
  monkeypatch.setattr(
    os.path,
    "getsize",
    lambda path: 400 * 1024 * 1024 if path == str(bundle) else real_getsize(path),
  )
  captured = {}

  class _Resp:
    status_code = 200
    text = ""

  client = scene_client.SceneClient("https://example.invalid", ca_cert=False)

  def _request(method, url, **kwargs):
    captured["method"] = method
    captured["url"] = url
    captured["timeout"] = kwargs.get("timeout")
    return _Resp()

  client._session.request = _request
  client.upload_mapping_bundle("scene-1", str(bundle), contributor="handheld-01")

  timeout = captured["timeout"]
  assert captured["method"] == "PUT"
  assert isinstance(timeout, (int, float))
  assert timeout >= 860
  assert "/mapping-artifacts/" in captured["url"]


def test_mapping_bundle_upload_retries_ssl_eof(tmp_path):
  bundle = tmp_path / "mapping.zip"
  bundle.write_bytes(b"zip-bytes")
  calls = {"n": 0}

  class _Resp:
    status_code = 200
    text = ""

  client = scene_client.SceneClient("https://example.invalid", ca_cert=False)

  def _request(method, url, **kwargs):
    calls["n"] += 1
    data = kwargs.get("data")
    # Consume the streaming body like urllib3 does, so a retry must rebuild it.
    if hasattr(data, "read"):
      while data.read(1024):
        pass
    if calls["n"] == 1:
      raise scene_client.requests.exceptions.SSLError(
        "HTTPSConnectionPool(host='example.invalid', port=443): "
        "Max retries exceeded with url: /mapping-bundle "
        "(Caused by SSLError(SSLEOFError(8, 'EOF occurred in violation of protocol')))"
      )
    return _Resp()

  client._session.request = _request
  client.upload_mapping_bundle("scene-1", str(bundle), contributor="handheld-01")
  assert calls["n"] == 2


def test_format_upload_progress_matches_overlay_parser():
  msg = scene_client.format_upload_progress("Uploading mesh", 12_582_912, 80_740_352)
  assert msg.startswith("Uploading mesh — ")
  assert " / " in msg
  assert " MB (" in msg
  assert msg.endswith("%)")
  # Keep in sync with web/static/js/app.js _updateBusyProgress.
  import re
  assert re.search(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*MB\s*\((\d+)%\)", msg)


def test_streaming_multipart_reports_monotonic_file_progress(tmp_path, monkeypatch):
  monkeypatch.setattr(scene_client, "_UPLOAD_PROGRESS_INTERVAL_S", 0)
  payload = b"x" * 10_000
  path = tmp_path / "map.glb"
  path.write_bytes(payload)
  seen = []
  body = scene_client.StreamingMultipart(
    [("map_type", "map_upload")],
    file_field="map",
    filename="map.glb",
    path=str(path),
    content_type="model/gltf-binary",
    on_progress=lambda sent, total: seen.append((sent, total)),
  )
  chunks = []
  while True:
    piece = body.read(1024)
    if not piece:
      break
    chunks.append(piece)
  body.close()
  data = b"".join(chunks)
  assert payload in data
  assert len(data) == len(body)
  assert seen[0] == (0, 10_000)
  assert seen[-1] == (10_000, 10_000)
  sent_values = [sent for sent, total in seen]
  assert sent_values == sorted(sent_values)
  assert all(total == 10_000 for _, total in seen)
  assert max(sent_values) == 10_000
