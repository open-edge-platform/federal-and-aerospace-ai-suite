<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Scenescape integration (handheld PoC)

The handheld connects to a **Scenescape edge node (EN)** running the
manager, scene controller, and broker.

Local mapping
remains available without an EN connection.

This guide describes integration, [map-scene-architecture.md](map-scene-architecture.md) separates the implemented
frame contract from proposed multi-map merge and probabilistic-field work.

## Prerequisites

| Service           | Check                                                        |
| ----------------- | ------------------------------------------------------------ |
| EN services       | Check manager, controller, and broker health **on the EN**   |
| Manager UI        | EN HTTPS URL reachable from the handheld                     |
| Handheld settings | Gallery gear opens Device Configuration                      |
| Scene connection  | Add/edit a gallery scene card manually or by QR and password |
| Detection         | Rail toggle; default prompt `person, chair`                  |
| RealSense + SLAM  | Running for live pose and metric depth on detections         |

### In-device setup

1. Add/edit a scene card with the EN URL, credentials, and scene name, or pair
   using the manager's scene QR and password.
1. Set a unique camera ID in Device Configuration. Open the scene card.
1. Map and save locally, then use **Upload Map** to publish the mesh and available
   SLAM bundle. Upload offers scene creation/attachment when necessary.

Device settings live in `app_settings.json`, scene records in
`scene_library.json`, and maps under `maps/<scene-id>/`, all beneath
`~/.local/share/scenescape-handheld/`. Scene settings contain credentials; redact
settings and diagnostics before sharing.

### Security limitations

TLS certificate verification is disabled through the app, see [Security Considerations](../../README.md#security-considerations) for details.

The handheld's own listeners (web viewer `11314`, rosbridge `9090`) bind to
`127.0.0.1` only and have no authentication, so they are not exposed to the
network. Do not change them to bind on other interfaces.

---

## Create scene from current GLB

**Goal:** Show the saved handheld mesh in the manager without changing unrelated
scene cameras.

### Create scene workflow

| Action                   | Scenescape sync?                                                                                                |
| ------------------------ | --------------------------------------------------------------------------------------------------------------- |
| **Upload Map**           | Uploads the current `baseline.glb` and shared SLAM mapping bundle to the linked scene                           |
| **Download Map**         | Downloads the scene GLB and mapping bundle and caches them locally                                              |
| **Save**                 | Stops SLAM cleanly, saves local geometry and SLAM artifacts, and attempts bundle creation; does not upload      |
| **Build / process scan** | Conditional server reconstruction job; produces a candidate for review, not an automatic shared-map replacement |

**REST path** (`handheld/sensor_agent/scene_client.py`):

1. `POST /api/v1/scene` — create scene by name (or find existing)
1. `POST /api/v1/scene/{uid}` — multipart GLB upload (`map_type=map_upload`)
1. `POST /api/v1/camera` — register handheld camera with RealSense intrinsics

### Verify scene creation

1. Use **Upload Map** after saving or generating the local mesh.
1. Open manager → scene **handheld-01** (or your `scene_name`).
1. 3D view shows uploaded GLB; orthographic thumbnail updates after processing.

### Notes

- Mesh generation and reusable SLAM persistence are separate results; inspect
  warnings if only one succeeds. The GLB is separate from `mapping_bundle.zip`.
- Bundles contain the RTAB-Map database (`rtabmap.db`)
  and available baseline metadata. A mesh alone cannot restore localization.
- Managers without mapping-artifact support may accept the mesh while the app
  reports a bundle warning; do not describe that result as a complete map transfer.
- If a shared mesh exists, Upload offers **Upload this Mesh** or
  **Download Existing Mesh**. Replacement is alignment-gated.
- Mesh-only download changes the viewer mesh, not the device's upload source.
  Each local save refreshes `contributor.glb`; re-upload prefers that contribution
  rather than the downloaded shared mesh. Older maps are preserved there before
  the first mesh-only download. Full SLAM bundle recall remains a distinct,
  state-replacing operation, not an automatic canonical-mesh sync mechanism.
- Controller reloads scene on manager `CMD_DATABASE` MQTT after map/camera DB update.

### Map coordinate frame (GLB alignment)

One persisted **`T_scene_map`** maps native SLAM coordinates into the shared scene.
It may include uniform scale from AprilTag Sim(3), not just rigid rotation and
translation. Viewer, detections, live camera pose, and mesh upload must agree on
this transform. Floor alignment can refine before save; saved alignment is reused
during localization. See [apriltag-alignment.md](../user-guide/apriltag-alignment.md).

| Stage                               | Frame                                                                           |
| ----------------------------------- | ------------------------------------------------------------------------------- |
| Native SLAM and local baseline      | Native map coordinates; do not rewrite SLAM for display alignment               |
| Handheld viewer                     | Applies `T_scene_map`, then the display-axis conversion                         |
| Scenescape upload                   | Staged GLB transformed into z-up scene coordinates; placement metadata verified |
| Downloaded shared GLB               | Scene placement respected, then converted into local map coordinates            |
| Manager 3D view / controller / ROIs | **z-up** scene frame                                                            |

Do not upload the raw baseline directly as a diagnostic shortcut: that bypasses
upload staging and can produce a mesh/pose mismatch. The ordinary linked-scene
upload is non-destructive on server errors; do not delete/recreate the scene to
work around an ambiguous response.

---

## Detections persist in Scenescape UI

**Goal:** Detected persons/chairs appear as tracked objects in the scene viewer.

### Detection workflow

| Piece           | Detail                                                                                         |
| --------------- | ---------------------------------------------------------------------------------------------- |
| Publisher       | Handheld detection worker                                                                      |
| Topic           | `scenescape/data/camera/{camera_id}`                                                           |
| Payload         | `handheld/detection/payload.py` — `id`, `timestamp`, `objects`, optional `extrinsics` / optics |
| Consumer        | Scene **controller** (in EN `scene` container)                                                 |
| UI subscription | `scenescape/regulated/scene/{scene_id}` — tracked object positions                             |

### Requirements for 3D tracks

1. Camera **registered** on the ([same scene](#create-scene-from-current-glb)), with durable `resolution`
   matching the RealSense stream when known.
1. Enable detection using the rail toggle. The device-global camera ID must
   match the registered camera. The default classes are `person, chair`.
1. **Metric depth** on detections (`distance` field) for 2D bbox → 3D lift (RealSense aligned depth).
1. **`extrinsics`** in payload (scene-frame optical-camera pose) — rigid
   `translation` + quaternion `rotation` `[x,y,z,w]` (no `scale`; MQTT schema
   also accepts Euler length 3). Analytics applies them as the camera's **live**
   pose when `pose_locked` is `false` (handheld default / unlocked). Durable REST
   calibration reloads only when the camera is locked. Optional MQTT
   `intrinsics` + `resolution` are ephemeral optics on the same unlocked path
   (resolution alone does not change projection).

Publication requires an allowed localization state, a usable pose, and broker
connectivity. It is withheld while lost or relocating. Local overlays can still
work without MQTT. Published frames include **zero-detection** frames: configured
`classes` are sent as empty arrays (`"person": []`, …) so the controller can retire tracks
and still receives `timestamp` + `extrinsics` for that frame.

The detection runtime uses a default `ttl_s` of 5 s on each MQTT message so the controller
coasts tracks between sparse or missed detections instead of expiring at ~0.33 s. With
`pose_locked=false`, live poses (and MQTT optics) persist across config refresh and do
not reset on a missing/invalid frame; locking (or deleting/re-registering) reloads
stored calibration. Pose-only MQTT frames (empty per-class objects + extrinsics) keep the
frustum moving when detection is off. Calibrated fixed IP cameras are written with
`pose_locked=true` so MapAnything REST poses stay authoritative.

**Manager upgrade note:** the additive `pose_locked` migration backfills _existing_
database cameras as locked (so fixed calibrations do not suddenly accept MQTT
extrinsics). New camera creates still default unlocked. The handheld repairs its
own camera to `pose_locked=false` on scene link / open and again when detection
MQTT connects, so live SLAM pose keeps working after an EN upgrade. Regulated
`cameras[]` carry `pose_provenance` (`class` `live`|`calibration`, plus `origin`);
the 3D UI follows when unlocked and `pose_provenance.class === "live"`. The
deprecated `dynamic_pose` flag is an alias of live during migration.

### Verify detection tracking

1. Enable detection; confirm a `Detection MQTT` log for the configured camera ID.
1. Manager → open scene → 3D view → **show tracked objects** enabled.
1. Subscribe in MQTT Explorer: `scenescape/regulated/scene/{scene_uid}/person` (and `chair`).
1. Walk through frame — tracks appear on the map mesh.

### Common failures

| Symptom                                        | Fix                                                                                                                               |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `Scenescape login failed (401)`                | Edit the scene card and check URL, username, and password                                                                         |
| MQTT connects, no tracks                       | `camera_id` not registered on scene                                                                                               |
| Tracks move but frustum stuck after EN upgrade | Camera still `pose_locked=true` from migration backfill — re-open/link scene or restart detection so handheld repairs to unlocked |
| Tracks flat/wrong                              | Missing `distance` or `extrinsics` — start SLAM, check TF                                                                         |
| Map activate/delete 403                        | Manager account must be a **superuser** for source-map mutate and scene QR pairing                                                |
| No MQTT                                        | Check EN HTTPS reachability and its `/mqtt` WebSocket proxy on port **443**                                                       |

---

## Handheld location and pose in the scene UI

**Goal:** See where the handheld camera is in the Scenescape 3D view.

### Two pose contracts, not interchangeable update mechanisms

| Mechanism                          | What moves in UI                                                                                 |
| ---------------------------------- | ------------------------------------------------------------------------------------------------ |
| **A. Detection MQTT `extrinsics`** | Live camera pose + object projections (quaternion; regulated `cameras[]` with `pose_provenance`) |
| **B. Camera REST pose update**     | Durable camera record (Euler XYZ degrees, `transform_type: "euler"`, `pose_locked`)              |

Live pose (**A**) is what the manager 3D viewer applies from the regulated scene
message when unlocked and `pose_provenance.class` is `live` (`cameras[].rotation`
is quaternion). REST (**B**) is stored calibration, not the normal handheld
live-pose transport. `publish_camera_pose_hz` is a removed app-setting key; do
not prescribe it as a current tuning control.

### Also required

- SLAM **tracking** (not `lost`) for live `map`→optical TF.
- The controller can retain the last received live pose when new observations
  stop. A visible stationary frustum is not evidence that localization is valid.

### Verify camera pose

1. Publish scene + start SLAM until localized.
1. Open scene 3D view — camera frustum for `handheld-01` moves with device.
1. MQTT Explorer: detection topic carries quaternion `extrinsics.rotation` (len 4);
   regulated scene `cameras[].rotation` is also quaternion.

---

## Tripwire and region events

**Goal:** Crossing a tripwire or entering a region fires events driven by handheld detections.

### Tripwire workflow

1. Draw **regions** and **tripwires** on the scene in manager UI (on the uploaded map).
1. Controller loads geometry on `CMD_DATABASE` refresh.
1. Detections → [3D tracks](#detections-persist-in-scenescape-ui) → controller evaluates region/tripwire membership.
1. Events published:

| Event    | Topic pattern                                                     |
| -------- | ----------------------------------------------------------------- |
| Region   | `scenescape/event/region/{scene_id}/{region_id}/{event_type}`     |
| Tripwire | `scenescape/event/tripwire/{scene_id}/{tripwire_id}/{event_type}` |

### Verify tripwire events

1. Create a **region** covering the area you walk through; enable person detection type if required.
1. Enable handheld detection + SLAM; walk a person (or yourself as `person`) through the region.
1. MQTT Explorer: watch `scenescape/event/region/...` and `scenescape/event/tripwire/...`.
1. Manager scene view: region/tripwire analytics update (see `scenescape3d.js` `CONSTANTS.EVENT` handler).

### Requirements

- Tracks must have valid **3D translation** (depth + extrinsics + intrinsics).
- Region/tripwire drawn in the **same coordinate frame** as the map GLB (why map publish matters before drawing ROIs).
- Detection category must match region/tripwire allowed types (e.g. `person`).

---

## Data flow (summary)

```text
Handheld                          Scenescape EN
────────                          ─────────────
staged GLB  ──REST──► Manager (scene map)
RealSense K   ──REST──► Manager (camera intrinsics)
SLAM bundle  ──REST──► Manager (mapping artifacts, when supported)

Scene pose + optional detections ──MQTT──► scenescape/data/camera/{camera_id}
                      └─► Controller ──► scenescape/regulated/scene/{uid}/…
                                        └─► Manager UI (tracks)
                      └─► scenescape/event/region|tripwire/…
```

---

## Settings alignment checklist

| Field                          | Must match                                                            |
| ------------------------------ | --------------------------------------------------------------------- |
| Device Configuration camera ID | Handheld camera registration and detection payload                    |
| Scene card name / UID          | Intended manager scene, not an unrelated scene with stale credentials |
| Device AprilTag size           | Physical print size and participating devices                         |
| GLB used for ROI drawing       | Same scene placement as camera pose and observations                  |

---

## Conditional and future work

- Server reconstruction is conditional on manager mapping-service availability,
  a linked scene, at least two captured keyframes, and stopped SLAM. The result
  is a candidate reviewed in Scenescape; it does not replace the default map.
- Generic UGV/UAV pose adapters, autonomous control, child-scene fusion, global
  bundle adjustment, probabilistic world-model fusion, and fleet orchestration
  are not delivered by this app.

---

## Related code

| Handheld                                                                                               | Scenescape                                          |
| ------------------------------------------------------------------------------------------------------ | --------------------------------------------------- |
| [Scene frame](../../handheld/map_manager/scene_frame.py)                                               | Shared map-to-scene transform                       |
| [REST client](../../handheld/sensor_agent/scene_client.py)                                             | Manager scene, camera, and artifact APIs            |
| [Scene sync](../../handheld/map_manager/scenescape_sync.py)                                            | Mesh staging, upload, download, and bundle transfer |
| [Detection worker](../../handheld/detection/worker.py)                                                 | Pose/observation publication and localization gates |
| [Payload](../../handheld/detection/payload.py) and [pose conversion](../../handheld/detection/pose.py) | MQTT quaternion versus REST Euler contract          |
