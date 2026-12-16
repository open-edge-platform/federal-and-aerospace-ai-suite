# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""keyframes artifact: session → standard manifest + frames zip."""

import json
import zipfile

import numpy as np
import pytest

pytest.importorskip("trimesh")

from handheld.map_manager import keyframes_bundle


def _session(tmp_path, n=6, step=0.5):
  session = tmp_path / "20260101T000000Z"
  (session / "frames").mkdir(parents=True)
  frames = []
  for i in range(n):
    rel = f"frames/{i + 1:06d}.jpg"
    (session / rel).write_bytes(b"\xff\xd8\xff\xd9" + bytes([i]))
    frames.append({
      "index": i + 1, "ref_id": 100 + i, "file": rel,
      "stamp_sec": 10 + i, "stamp_nsec": 5,
      "camera_location": {"translation": [i * step, 0.0, 1.2],
                          "rotation": [1.0, 0.0, 0.0, 0.0]},
    })
  manifest = {
    "session_id": session.name, "created_at": "2026-01-01T00:00:00Z",
    "finished_at": "2026-01-01T00:01:00Z", "frame": "map",
    "intrinsics": {"width": 640, "height": 480, "fx": 600.0, "fy": 601.0, "cx": 320.0, "cy": 240.0},
    "frames": frames,
  }
  (session / "manifest.json").write_text(json.dumps(manifest))
  return session


def test_bundle_has_standard_manifest_and_frames(tmp_path):
  session = _session(tmp_path)
  out = tmp_path / "kf.zip"
  manifest = keyframes_bundle.build_keyframes_bundle(
    session, out, contributor="handheld-01",
    fiducials=[{"type": "apriltag", "id": "3"}], cfg={})

  with zipfile.ZipFile(out) as z:
    names = set(z.namelist())
    stored = json.loads(z.read("manifest.json"))
  assert "manifest.json" in names
  assert stored == manifest
  assert manifest["method"] == "keyframes"
  assert manifest["contributor"] == "handheld-01"
  assert manifest["fiducials"][0]["id"] == "3"
  assert manifest["source"]["session_id"] == session.name
  cams = manifest["cameras"]
  assert len(cams) == 6 and all(c["kind"] == "observed" for c in cams)
  assert all(c["file"] in names for c in cams)
  assert cams[0]["intrinsics"] == {"width": 640, "height": 480, "fx": 600.0, "fy": 601.0, "cx": 320.0, "cy": 240.0}
  assert cams[1]["translation"] == [0.5, 0.0, 1.2]
  assert cams[1]["quaternion_xyzw"] == [1.0, 0.0, 0.0, 0.0]
  assert manifest["stats"] == {
    "captured_frames": 6, "uploaded_frames": 6, "culling": manifest["stats"]["culling"]}


def test_bundle_culls_static_frames_and_caps_count(tmp_path):
  session = _session(tmp_path, n=40, step=0.01)  # camera creeps 0.39 m total
  out = tmp_path / "kf.zip"
  manifest = keyframes_bundle.build_keyframes_bundle(session, out, cfg={})
  # Motion is measured from the last kept frame, so the 0.15 m default admits
  # a frame every 15 steps: index 0, 15, 30.
  assert manifest["stats"]["uploaded_frames"] == 3

  session2 = _session(tmp_path / "b", n=120, step=1.0)
  manifest = keyframes_bundle.build_keyframes_bundle(
    session2, tmp_path / "kf2.zip", cfg={"max_upload_frames": 500})
  assert manifest["stats"]["uploaded_frames"] == keyframes_bundle.MAX_FRAMES

  manifest = keyframes_bundle.build_keyframes_bundle(
    session2, tmp_path / "kf3.zip", cfg={"max_upload_frames": 12})
  assert manifest["stats"]["uploaded_frames"] == 12


def test_bundle_rejects_empty_session(tmp_path):
  session = tmp_path / "empty"
  (session / "frames").mkdir(parents=True)
  (session / "manifest.json").write_text(json.dumps({"frames": []}))
  with pytest.raises(ValueError):
    keyframes_bundle.build_keyframes_bundle(session, tmp_path / "x.zip", cfg={})


def test_bundle_poses_are_converted_to_scene_frame(tmp_path):
  import numpy as np
  session = _session(tmp_path, n=2, step=1.0)
  out = tmp_path / "kf.zip"
  # Scene frame = map frame rotated 180 deg about X and lifted 2 m.
  T = np.array([[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, -1, 2.0], [0, 0, 0, 1]], dtype=float)
  manifest = keyframes_bundle.build_keyframes_bundle(session, out, cfg={}, T_scene_map=T)

  assert manifest["frame"] == "scene"
  c0, c1 = manifest["cameras"]
  assert np.allclose(c0["translation"], [0.0, 0.0, 0.8])
  assert np.allclose(c1["translation"], [1.0, 0.0, 0.8])
  # Rx(180) composed with the session's Rx(180) is identity.
  assert np.allclose(c0["quaternion_xyzw"], [0.0, 0.0, 0.0, 1.0])

  # Without a transform the poses pass through untouched and stay labelled map.
  plain = keyframes_bundle.build_keyframes_bundle(session, tmp_path / "kf2.zip", cfg={})
  assert plain["frame"] == "map"
  assert plain["cameras"][1]["translation"] == [1.0, 0.0, 1.2]
