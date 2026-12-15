<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Scenescape Handheld

Scenescape Handheld showcases moving-camera support through a Scenescape scene controller.

The handheld is the
first form factor; UGVs (uncrewed ground vehicles) and UAVs (uncrewed aerial
vehicles) motivate the wider goal of independently localized systems working in
a shared scene frame.

Current workflows include:

- Running RealSense-backed handheld mapping workflows.
- Viewing live camera and map overlays.
- Linking to an existing Scenescape scene.
- Floor calibration and AprilTag alignment of local maps to a shared scene.
- Saving and transferring meshes and SLAM map bundles.
- Publishing live camera pose and optional depth-enriched object detections.
- Voice control, status indicators, and diagnostics.

The handheld runs the client and local ROS processes. Scenescape manager,
controller, broker, and optional mapping services run on a separate edge node
(EN). Local mapping can be used without a manager connection.

Follow steps from [getting started](./getting-started.md) to install, start and use the application.
