# Engineering Handoff Memory

## Scope and evidence

Repository-local reference for engineering analysis and productization, reviewed
2026-11-05 against `main` at `c28cd08`. It records implementation facts and known
constraints, not release certification or standing instructions to change code.
Recheck code when this note ages. The initial documentation handoff did not
change application code or branches. The subsequent mesh-contribution repair
below changes the local save/upload path; it does not change controller APIs.

The app is showcasing and exercising moving-camera support through a
Scenescape scene controller. The handheld is the initial form factor. UGVs and
UAVs motivate sharing observations from independently localized autonomous and
human-held systems, but generic robot pose adapters, navigation, mission control,
and fleet orchestration are not implemented here.

Current operator references: [getting started](../user-guide/getting-started.md),
[integration](scenescape-integration.md), [alignment](../user-guide/apriltag-alignment.md),
and [voice commands](../user-guide/voice-commands.md).

## Deployment and runtime

- Ubuntu 24.04/ROS 2 Jazzy or Ubuntu 26.04/ROS 2 Lyrical, PySide6/Qt WebEngine, a Three.js browser view, and
  exactly one compatible RealSense camera. D435i/D455 are documented examples;
  engineering must define and qualify the release hardware matrix.
- The handheld runs the client, camera, rosbridge, SLAM, and local inference.
  Scenescape manager, controller, broker, and optional mapping services run on a
  separate EN. Never start the Scenescape service stack on the handheld.
- Default local listeners, bound to `127.0.0.1` only: HTTP host `11314`,
  rosbridge `9090`. The bridge port is configurable. Launch through [launch-app.sh](../../scripts/launch-app.sh).
- RTAB-Map is the supported SLAM backend.

## Implementation map

| Surface                                     | Owning code                                                                                                                                                                                                                                                                        |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Startup, process wiring                     | [main.py](../../handheld/main.py), [launch/](../../launch/)                                                                                                                                                                                                                        |
| Qt/browser actions, save, scene link, Build | [window.py](../../handheld/ui/window.py)                                                                                                                                                                                                                                           |
| Session UI and gallery                      | [app.js](../../web/static/js/app.js), [gallery.js](../../web/static/js/gallery.js)                                                                                                                                                                                                 |
| Device settings and defaults                | [app_settings.py](../../handheld/app_settings.py)                                                                                                                                                                                                                                  |
| Per-scene credentials and map selection     | [scene_library.py](../../handheld/map_manager/scene_library.py), [scene_pairing.py](../../handheld/map_manager/scene_pairing.py)                                                                                                                                                   |
| Map lifecycle and persistence               | [map_manager.py](../../handheld/map_manager/map_manager.py), [baseline_store.py](../../handheld/map_manager/baseline_store.py), [mapping_bundle.py](../../handheld/map_manager/mapping_bundle.py)                                                                                  |
| Native-to-scene transform                   | [scene_frame.py](../../handheld/map_manager/scene_frame.py), [tf_utils.py](../../handheld/map_manager/tf_utils.py)                                                                                                                                                                 |
| Floor and AprilTag alignment                | [floor_calibrator.py](../../handheld/map_manager/floor_calibrator.py), [floor_level.py](../../handheld/map_manager/floor_level.py), [tag_placement.py](../../handheld/map_manager/tag_placement.py), [apriltag_scene_align.py](../../handheld/map_manager/apriltag_scene_align.py) |
| ROS data and pose access                    | [ros_integration.py](../../handheld/map_manager/ros_integration.py)                                                                                                                                                                                                                |
| REST and map transfer                       | [scene_client.py](../../handheld/sensor_agent/scene_client.py), [scenescape_sync.py](../../handheld/map_manager/scenescape_sync.py)                                                                                                                                                |
| Detection, ranging, and live MQTT           | [detection/](../../handheld/detection/), [mqtt_agent.py](../../handheld/sensor_agent/mqtt_agent.py)                                                                                                                                                                                |
| Voice and camera snapshots                  | [voice/](../../handheld/voice/), [voice_dispatch.js](../../web/static/js/voice_dispatch.js), [snapshot_handler.py](../../handheld/ui/snapshot_handler.py)                                                                                                                          |

## Contracts to preserve and test

### Shared coordinates

- Native SLAM geometry/poses stay in their map frame. Boundary conversion uses
  `T_scene_entity = T_scene_map @ T_map_entity`. Viewer, mesh upload, pose, and
  object observations must agree; alignment must not rewrite the SLAM artifact.
- `T_scene_map` and legacy `map_frame_align` metadata are synchronized by
  `SceneFrame`. AprilTag alignment may embed uniform scale (Sim(3)); review scale
  handling wherever a matrix is converted into rotation or camera extrinsics.
- Floor tap one-shot locks `T_scene_map`. Save places tags and freezes the
  result. Localization reuses saved alignment.
- Device-local `apriltag_size_m` defaults to 0.162 m and is not overridden by a
  linked scene's tag size. Participating devices must be configured consistently.
- Tag placement needs repeated consistent samples and at least three usable
  non-collinear correspondences. First-mapper save uses floor tags; followers
  solve against stored scene marker centers. Save may succeed without placed
  tags, and marker writes may be pending until upload. Check the registry.
- Solver defaults include a 0.15 m RMSE ceiling and scale limits 0.5 to 2.0.
  These are algorithm gates, not demonstrated application accuracy guarantees.

### Live camera and observations

- MQTT input is `scenescape/data/camera/{camera_id}`. Messages include camera ID,
  timestamp, objects, rigid scene-frame optical-camera `extrinsics` (no
  `scale`), and optional ephemeral `intrinsics` / `resolution` when available.
- Live MQTT and regulated camera rotations use quaternion `[x,y,z,w]`. Stored
  REST camera calibration uses XYZ Euler degrees and `transform_type: euler`.
  Preserve the distinction in [pose.py](../../handheld/detection/pose.py).
- The moving handheld stays unlocked (`pose_locked=false`); calibrated fixed
  cameras use `pose_locked=true`. The app repairs its own camera lock on
  connection paths. EN upgrades must include the corresponding
  manager/controller support; existing migrated cameras may remain locked until
  repaired. Regulated UI follow uses `pose_provenance.class === "live"`.
- [camera_presence.py](../../handheld/camera_presence.py) gates publication, rejecting
  `lost` and `relocating`. A running mapper can publish before first loop closure;
  the gate alone does not establish shared-marker alignment or a quality bound.
- With detection off, pose-only frames contain empty per-class object arrays so
  controller observation processing still updates the camera. Do not replace
  them with an omitted `objects` field. Track-clear frames have separate semantics.
- Detection uses RGB boxes plus aligned depth for metric ranging. Local boxes
  do not prove MQTT delivery or 3D tracking. Stopping publication does not erase
  the controller's last pose; existing tracks can coast until retired.

### Persistence, upload, and reconstruction

- Save stops SLAM for native persistence; mesh save and reusable bundle creation
  can have different outcomes. Do not report a mesh-only success as reusable SLAM.
- `mapping_bundle.zip` contains the RTAB-Map database and available
  baseline metadata. `baseline.glb` is transferred separately. A GLB cannot
  substitute for `rtabmap.db`. Missing artifact support on older managers can be a warning.
- Upload stages geometry into scene coordinates. Do not bypass staging by
  uploading the raw local baseline. Download respects shared mesh placement and
  converts it back into the device's map frame.
- Mesh-only download can replace the viewer's `baseline.glb`, but must not
  replace the upload contribution. Local commits refresh `contributor.glb`;
  linked-scene upload prefers that file. For older maps, mesh-only download
  preserves the baseline there before replacing the viewer mesh. Repeated
  downloads keep the contribution intact. A previously overwritten original
  without a preserved copy cannot be reconstructed by this fix.
- Full map recall is not mesh-only synchronization: it replaces native SLAM
  artifacts and alignment metadata too. Do not automatically recall bundles on
  connection as a way to synchronize canonical display geometry, or assume a
  pre-recall contribution still belongs to the new native frame.
- The normal `push_to_linked_scene` path does not recreate a scene on an HTTP
  500 and does not recalibrate unrelated cameras. Some older link/calibration
  paths remain: audit all callers rather than assuming this safety is universal.
- Build is conditional on manager mapping availability, linked scene, at least
  two captured keyframes, and stopped SLAM. `processScan` is a legacy alias for
  `reconstructScene`. It starts a manager-owned job and reports a candidate for
  review; it does not automatically replace the shared map or calibrate peers.
- RTAB-Map localization is implemented with the application's geometry-integration
  gate; avoid reintroducing `set_mode_localization` without investigating the
  vocabulary/persistence issue documented in [window.py](../../handheld/ui/window.py).

## Data, diagnostics, and security

- Data root: `~/.local/share/scenescape-handheld/`. Device settings:
  `app_settings.json`; scene library: `scene_library.json`; per-scene maps:
  `maps/<scene-id>/`. Review migration and backup behavior before altering schemas.
- Main rotating log: `handheld.log` beneath the data root. Launcher mirror:
  `/tmp/scenescape-handheld.log`. Inspect localization transitions, save warnings,
  REST failures, and MQTT connectivity when reproducing faults.
- Scene settings contain credentials. Do not commit runtime settings, logs,
  recorded imagery, maps, or model weights as handoff evidence without review
  and redaction. Restrictive file permissions are not encrypted secret storage.
- Default MQTT uses anonymous WebSocket TLS on HTTPS port 443 at `/mqtt`, with
  certificate verification disabled. REST defaults also skip verification.
  Configuring REST CA verification does not fix WebSocket verification. Broker
  authentication/ACLs, TLS, local endpoint exposure, and credential storage need
  explicit productization decisions, not preservation as release defaults.

## Cleanup notes

- The `publish_camera_pose_hz`, `mapping_url`, and `max_fps` keys are sanitized
  out of app settings; do not document them as supported knobs.
- [map-scene-architecture.md](map-scene-architecture.md) documents the current
  frame contract only. Multi-map global BA is not a handheld feature.

## Verification and release decisions

From the repository root, with the installed virtual environment:

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q \
  tests/test_scene_frame.py tests/test_coordinate_frames.py \
  tests/test_scene_camera_presence.py tests/test_apriltag_align.py \
  tests/test_push_linked_scene.py
```

This focused check passed 25 tests on 2026-11-05, with one trimesh deprecation
warning. Disabling external pytest plugin autoload makes this check reproducible
in the ROS environment; it does not substitute for full-suite qualification.
Current [conftest.py](../../tests/conftest.py) isolates test data from real app state;
older notes about the full suite's isolation defects are not current evidence.
Additional tests live under [tests/](../../tests/); capture-dependent tests may skip
when their generated fixtures are absent. Do not launch hardware or EN services
merely to run the focused unit tests.

Before release, engineering must define supported cameras/devices and SLAM
backends, supported EN API revisions, accuracy/latency/recovery/endurance targets,
dependency/model packaging, security policy, and support diagnostics. Validate
fresh install, map round-trip, tracking loss/recovery, network interruptions,
and coexistence with another scene camera on actual hardware and EN. Unit tests
do not establish those end-to-end outcomes or UGV/UAV interoperability.
