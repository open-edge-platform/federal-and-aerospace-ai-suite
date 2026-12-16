<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Getting Started

## Installation

From the repository root:

```bash
cd soldier/applications/spatial-awareness
./install.sh
```

The installer will:

1. Install all required apt dependencies.
1. Add the ROS 2 apt repository - Lyrical for Ubuntu 26.04, Jazzy otherwise.
1. Install ROS 2 + required ROS packages.
1. Configure RealSense host permissions (udev rules + user groups).
1. Create `.venv` with system ROS packages visible.
1. Install Python dependencies and CPU PyTorch.
1. Download models:
   - `yolov8s-worldv2.pt` to `~/.local/share/scenescape-handheld/models`
   - `ViT-B-32.pt` to `WEIGHTS_DIR/clip` (Ultralytics-configured, defaults to `./weights/clip`)
   - `whisper-tiny.en-int8-ov` to `~/.local/share/scenescape-handheld/models`
1. Check rosbridge port availability.

Note: after first install, a full reboot is the most reliable way to apply
new group membership, udev permission changes, and service masking. If needed,
a logout/login may work, but reboot is recommended.

The installer uses vendor-neutral OpenGL/EGL development packages and does not
upgrade already-installed apt packages, avoiding unnecessary graphics dependency
changes on reruns with Intel GPU repository pins.

## Start the App

Launch from desktop icon (`Scenescape Handheld`) or:

```bash
cd soldier/applications/spatial-awareness
./scripts/launch-app.sh
```

The startup screen initializes:

- camera process
- local camera stream
- rosbridge

Edit and Device forms temporarily leave fullscreen so
the system on-screen keyboard can appear above the window.

### Device configuration

The gear opens **Device Configuration**:

- camera name / ID (use a unique camera ID for each simultaneously connected device to the EN),
- maximum depth,
- floor assumptions,
- AprilTag size (in meters),
- ROS bridge port.

Camera identity is device-global and applies
to every scene.

## Connect To Scenescape

The app opens on a **Scenes** gallery.

Use **+** (next to the gear) to add a
scene, or the card pencil to edit / delete.

On Add/Edit, scan the manager’s
scene QR and enter the manager password in either order,
then tap **Save**.

Wrong passwords that the manager rejects show **Incorrect password** on the form.

URL / username / name / optional UID may also be entered manually.

A scene name alone
can be saved for local-only mapping; manager details are optional unless pairing
or connecting to Scenescape.

Scene records contain credentials. Do not commit the data directory or attach unredacted settings, bundles, or logs to tickets.

## Mapping and Mesh

Typical flow:

1. Open a scene and start localization/mapping. New scans need mapping enabled;
   saved, reusable maps allow localization with mapping off.
1. Point at the floor and tap the intended floor origin when prompted. That
   tap locks `T_scene_map` for the map version.
1. For shared-frame alignment, observe at least three non-collinear AprilTags
   repeatedly while mapping. For the first mapper, place those tags on the
   floor being established. See [AprilTag alignment](apriltag-alignment.md).
1. Stop a mapping session and choose **Save** or **Discard**. Save stops SLAM
   cleanly, persists its map, generates the mesh, and attempts to write
   `mapping_bundle.zip`.
1. Use **Upload Map** to transfer saved artifacts. If a shared mesh already
   exists, choose **Upload this Mesh** to replace it or **Download Existing Mesh**
   to keep the shared mesh and place it in this local map. **Cancel** closes the
   prompt without starting either transfer. Upload without an existing shared
   mesh also asks for confirmation.
1. **Download Map** recalls the shared mesh and map
   bundle. A GLB is visualization geometry, not a replacement for a SLAM database.
   Confirm **Download** to replace local map state, or choose **Cancel**
   to leave it untouched.

Shared-map replacement is alignment-gated. A local save can still succeed when
tags cannot be placed; check **ALIGN** and the save result before publishing.

## Live Pose and Detection

With a linked scene and localized device, the app publishes the moving camera's
scene-frame pose, even if detection is off. Enable detection to send
depth-enriched observations as well as local overlay boxes. Detection is off by
default; the default prompt is `person, chair`.

In the EN manager's 3D view, verify that the camera frustum follows the device
and detections line up with the mesh. If the camera frustum is not moving try to [synchronize the handheld clock](#synchronize-the-handheld-clock) with the EN.

## Optional Server Reconstruction

**Build** appears only when the linked manager reports an available mapping
service. It requires a linked scene, at least two captured keyframes, and SLAM
stopped. It uploads posed keyframes and starts a server job. Review the resulting
candidate in Scenescape; it does not automatically replace the shared map or
recalibrate other cameras. This is separate from local mesh save.

## Voice Commands

Tap the **VOICE** button on the right rail to enable listening, then speak a command.

Phrases are fixed — see [voice-commands.md](voice-commands.md).

## Troubleshooting

### Logs and Diagnostics

- Main log file: `~/.local/share/scenescape-handheld/handheld.log`
- Launcher mirror log: `/tmp/scenescape-handheld.log`

### Verify Hardware

Connect the Intel RealSense camera, then run:

```bash
lsusb | grep -i realsense
v4l2-ctl --list-devices
```

You should see a RealSense USB device and `/dev/video*` nodes.

### Synchronize the Handheld Clock

The handheld and Scenescape clocks must be close. If their difference is too
large, Scenescape may treat incoming detections and camera-position messages as
stale and omit them. Before starting a session, synchronize the handheld to the
Scenescape manager's clock:

```bash
sudo ./scripts/sync_time.sh <scenescape-manager-host>
```

This is a best-effort adjustment based on an HTTPS request's `Date` header, not
NTP. Request latency and the manager's clock can affect accuracy, so it is not
ideal for precise or reliable time synchronization.

### Validate Runtime Services

If preview is blank or stale:

```bash
ss -ltnp | grep -E '11314|9090'
tail -n 200 ~/.local/share/scenescape-handheld/handheld.log
```

Expected listeners, both bound to loopback (`127.0.0.1`) only:

- `127.0.0.1:11314`: web viewer
- `127.0.0.1:9090`: rosbridge websocket

### Common Recovery

If the app closed unexpectedly and ports are still occupied:

```bash
ps -ef | grep -Ei 'rosbridge_websocket|camera.launch.py' | grep -v grep
```

Terminate stale processes, then relaunch.
