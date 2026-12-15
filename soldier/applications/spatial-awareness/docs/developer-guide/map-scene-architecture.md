<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Map and scene frame architecture

## Design principles

| Principle                                | Meaning                                                                                                           |
| ---------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| **SLAM owns pose and geometry**          | RTAB-Map runs in its native `map` frame. Loop closure, BA, and DB persistence stay inside the SLAM subsystem.     |
| **One scene frame for consumers**        | Display and publishing share a persisted `T_scene_map`; AprilTag Sim(3) may add uniform scale.                    |
| **No feedback from analytics into SLAM** | Floor leveling and Scenescape alignment never rewrite SLAM parameters or integration poses mid-session.           |
| **Committed maps are explicit**          | Save / send / Build publish versioned artifacts; the device does not silently edit a parallel baseline authority. |

---

## Coordinate frames

### SLAM map frame (`map`)

- REP-103 **z-up**, right-handed — same convention as RTAB-Map / ROS `map`.
- Authoritative for: `rtabmap.db`, optimized node poses, `/cloud_map`, keyframe graph.
- **Internal only** to the SLAM subsystem and short-lived edge processing.

### Scene frame (`scene`)

- Gravity-leveled, floor-grounded frame used for **human interpretation** and **downstream analytics**.
- Defined once per map version by **`T_scene_map`** (4×4 transform: map → scene; may include
  uniform scale from AprilTag Sim(3) alignment — see [apriltag-alignment.md](../user-guide/apriltag-alignment.md)).
- Used for: handheld viewer, Scenescape 3D view, object detections, camera pose publish, map mesh as seen by users.

### Composition (single rule everywhere)

```text
T_scene_entity = T_scene_map @ T_map_entity
```

Examples:

- Camera: `T_scene_cam = T_scene_map @ T_map_cam` (live SLAM pose).
- Mesh vertex: `p_scene = T_scene_map @ p_map`.
- Detection lifted to world: express in scene frame before MQTT publish.

### When `T_scene_map` is set and frozen

| Event                       | Action                                                                                                                     |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| Floor tap (“Set the floor”) | One-shot RANSAC on the tapped depth patch; the tapped point becomes the scene origin. `T_scene_map` is locked immediately. |
| Mapping / save / localize   | Reuse the frozen `T_scene_map`.                                                                                            |
| User “Recalibrate floor”    | Bump map version or explicit sub-version; re-estimate `T_scene_map` only then.                                             |

**Up vs floor** (`floor_level.py`, App Settings → Floor):

- _Assume level floor_ (default): scene +Z = tapped floor normal. IMU gravity is reported as `floor_tilt_deg` only.
- Unchecked (terrain): scene +Z = IMU gravity (`gravity_estimator.py`, map-frame EMA). If the floor is within _Snap angle_ of gravity it is snapped to z = 0; otherwise it stays a tilted plane through the origin, stored as `floor_plane_scene` in baseline meta (`floor_level: false`).

**Floor lock (one-shot):** tap → RANSAC on the depth patch → `level_scene_frame` →
`SceneFrame.lock_from_floor_cal`. Mesh remesh/crop is separate and must not replace
floor leveling. See `floor_calibrator.py`, `floor_level.py`, and save-time
`tag_placement.py`.

---

## Single transform for all Scenescape publish paths

Everything crossing the edge → Scenescape boundary uses the **same** `T_scene_map` for map version **N**:

| Artifact          | SLAM-side source                 | Published form                                                                    |
| ----------------- | -------------------------------- | --------------------------------------------------------------------------------- |
| Map mesh (GLB)    | Native-map baseline              | Stage geometry through `T_scene_map` at publish; verify scene placement           |
| Camera pose       | Native-map optical-camera pose   | Scene-frame optical-camera pose via MQTT; REST calibration is a separate contract |
| Object detections | RGB boxes + aligned metric depth | Publish boxes and distance with the same scene-frame camera extrinsics            |

**Viewer parity:** Handheld Three.js and Scenescape manager/controller apply **identical** `T_scene_map` for the same scene UID and map version. No separate “upload align” vs “local align” paths.

**Current implementation:** [scene_frame.py](../../handheld/map_manager/scene_frame.py)
owns persisted `T_scene_map` and map-to-scene pose/point conversion. It is used at
consumer boundaries, not to rewrite native SLAM or geometry integration.

---

## References

- [scenescape-integration.md](scenescape-integration.md) — current REST/MQTT behavior.
- `handheld/map_manager/scene_frame.py` — `T_scene_map`, `map_to_scene_pose/points`.
- Floor: `floor_calibrator.py` (one-shot tap), `floor_level.py` (level/snap), `gravity_estimator.py`.
- Save gather uses RTAB `/cloud_map` when `RTAB_MAP_AUTHORITY = True` in `config.py`.
