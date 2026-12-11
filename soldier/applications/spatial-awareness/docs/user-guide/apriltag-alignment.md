<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# AprilTag cross-app map alignment

Align independently initialized local maps to the Scenescape frame using shared
AprilTag IDs. Native SLAM artifacts are not rewritten
by alignment. Application stores the result as `T_scene_map` in baseline metadata.

Cross-app alignment **requires** AprilTag Sim(3). There is no manual mesh nudge
and no ICP/auto-align of one GLB to another.

## Tag setup

- Family: **tag36h11** (same as manager autocalibration).
- Physical size: **Device Configuration -> AprilTag size** (default **0.162 m**,
  black-square edge). A linked scene's `apriltag_size` does not override this
  device-local setting. Configure participating devices consistently.
- Use at least three non-collinear tags with repeated observations. The first
  mapper's save path can use floor tags with the locked floor plane, so place
  those tags on the intended floor, not arbitrarily on walls or stands.

## Workflow

1. **First mapper:** tap the floor origin, map with floor tags in view, then
   stop and save. Save robustly places tag centers from the walk and keeps the
   locked map-to-scene transform. If the scene registry is empty, it seeds
   CalibrationMarker positions when connected, or records pending markers for a
   later upload. Check the save message and **ALIGN** status.
1. **Next independently mapped device:** join the same scene, map while viewing
   the same IDs, then save. At least three matching, non-collinear tag centers
   are needed for the Sim(3) solve against the scene registry. Verify alignment
   before replacing any shared mesh.
1. **Upload:** when a shared mesh exists, choose **Download Existing Mesh** to
   keep it, or **Upload this Mesh** to replace it with the aligned local mesh.

There is no Align button. Merely seeing three IDs during the walk does not prove
save-time placement or scene registration succeeded. A local map is still saved
when tags cannot be placed; marker-write failures may be deferred until upload.

Replace-as-scene-map still requires an `apriltag*` `align_source` (Upload
preflight). Localization-only sessions do **not** run tag detection; they reuse
the frozen `T_scene_map` / `T_scene_arkit` from meta.

## Scene Create / Attach

Mapping without a controller remains valid (local orbit / demo).

When Upload (or Link) needs the manager and credentials work:

- Exact scene-name match → quiet attach.
- Otherwise a chooser: **Create "{name}"** · **Attach: …** · **Not now**.
- **Not now** keeps mapping locally; LINK/CTRL stays red until linked.

## Canonical scene map (GLB + placement)

The scene’s `map` GLB is the **canonical mesh** shown in the manager orbit and
on both handhelds after Download/reload. Native DB / ARWorldMap remain for tracking.

**Canonical = GLB bytes + placement in scene frame** (mesh TRS). Identity
placement is common when the writer baked vertices into scene frame; a later
device (often iOS) may publish with **non-identity** placement after AprilTag
Align into an already-calibrated scene.

Upload prompt when a scene map already exists:

- **Upload this Mesh** — upload this device's GLB as the scene mesh. The local
  copy remains in this contributor's archive. Requires AprilTag Align first.
- **Download Existing Mesh** — leave the shared GLB unchanged, download it, and place it
  in the local map with `inv(T_scene_map)` from the AprilTag solve.

## Notes

- Detection is **live RGB / AR frames while mapping only** — never from the GLB
  or while localizing. Turn **Map** on (with a saved map it defaults off).
- Tag boxes draw on the HUD whenever tags are seen while mapping.
- Scale is a uniform Sim(3) factor baked into `T_scene_*` (not into the SLAM DB).
- Status pill **ALIGN** is green only for `apriltag` / `apriltag+floor` sources.
  Yellow means at least three tags have been seen while mapping but tag alignment
  is not locked. It is not a guarantee of accepted tag centers.
- Mesh ICP / auto-aligning a new GLB to an old GLB is intentionally out of scope.
- A single **Layers** control toggles live geometry while STARTed (Linux points /
  iOS ARKit mesh+planes) and the saved mesh in orbit.

## Troubleshooting

- **ALIGN stays yellow:** Stop and save; check the placement result. Centers need
  repeated, consistent samples within the saved geometry bounds, and a follower
  needs at least three matching registry IDs. Recheck print size and floor coverage.
- **First device never seeds markers:** The scene must be linked (valid
  credentials). CalibrationMarker rows appear under
  `/api/v1/calibrationmarkers?scene=<uid>`. Save can defer marker writes; retry
  upload and verify the registry before introducing a second mapper.
- **Second device “matched 0”:** Observe the same IDs the first mapper seeded
  (tag36h11), confirm that registry writes succeeded, and check device tag size.

Implementation: [save-time placement](../../handheld/map_manager/tag_placement.py),
[scene marker synchronization](../../handheld/map_manager/apriltag_scene_align.py),
and [Sim(3) solver](../../handheld/map_manager/apriltag_align.py).
