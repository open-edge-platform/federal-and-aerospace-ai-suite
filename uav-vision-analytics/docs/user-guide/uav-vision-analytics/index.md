# UAV Vision Analytics Application

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/tree/release-2026.3.0/uav-vision-analytics">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/release-2026.3.0/uav-vision-analytics/README.md">
     Readme
  </a>
  <a class="icon_download" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/releases/download/2026.3.0/uav-mission-apps.zip">
     Download Package
  </a>
</div>
hide_directive-->

UAV Vision Analytics demonstrates how AI-based object detection can be integrated with
Uncrewed Aerial Vehicle (UAV) flight controller telemetry on a companion compute platform.

Based on DL Streamer Pipeline Server, the application processes video from a UAV-mounted
camera or a simulated video file, detects common objects across 80 classes (person, car,
truck, bus, bicycle, motorcycle, and more), and outputs an RTSP stream annotated with MAVLink
telemetry (GPS, altitude, speed, heading). The stream is consumable by any capable client,
such as QGroundControl (QGC), VLC, and ffplay.

The application runs YOLO11s, the pretrained small object detection model from Ultralytics.
Each camera pipeline can optionally also run a Vision-Language Model (VLM) alongside
detection to publish natural-language scene captions over MQTT.

![UAV drone](../_assets/fedaero-drone.svg)

## Architecture

![uav vision analytics application architecture](../_assets/FedAero-uav-vision-architecture.svg)

| Component                                      | Role                                                                                                    |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| RTSP / Video File / Live Camera Streams        | Input video source — UAV camera feed, a recorded video file, or a simulated RTSP stream                 |
| MAVLink UAV Telemetry                          | Telemetry input — GPS, altitude, speed, and heading received from the flight controller over UDP        |
| DL Streamer Pipeline Server (CPU / GPU / NPU)  | Core inference engine — runs YOLO11s object detection and renders the telemetry overlay on each frame   |
| RTSP Stream with Detection & Telemetry Overlay | Annotated output stream — processed video with bounding boxes and telemetry overlay, served over RTSP   |

## Deployment

The application supports two deployment modes, depending on whether an external SDK is
available:

- [Standalone Mode (Pymavlink)](./deploy/deploy-standalone.md): a self-contained
  mode that uses PX4 SITL simulation and Pymavlink for MAVLink communication. No external
  dependencies are required.
- [UAV Mission Compute SDK Mode](./deploy/deploy-uavsdk.md): an integration mode
  that connects to a running instance of the UAV Mission Compute SDK, enabling full mission
  control and multi-camera pipeline management.

Pair it with the [UAV Ground Station](../uav-ground-station/index.md) to view the live video,
scene captions, and host utilization from a separate machine.

### Deployment and Usage

Follow these steps to deploy and use the application:

1. [Install UAV Vision Analytics Application](./install-uav-app.md) — Choose and follow the deployment mode that matches your setup (Standalone or UAV Mission Compute SDK).
2. [How To Use](./how-to-guides.md) — Operate the application: QGroundControl, the ground station, deployment modes, troubleshooting.
3. [How to Customize](./how-to-customize.md) — Change cameras, models, pipelines, the overlay and live-search tuning.

Alternatively, on an Ubuntu 24.04 target, use [Installation on Ubuntu](./installation-on-ubuntu.md)
to install and start the application with the OEP CLI Installer in place of step 1.

<!--hide_directive
:::{toctree}
:hidden:

Install UAV Vision Analytics <./install-uav-app.md>
Installation on Ubuntu <./installation-on-ubuntu.md>
How To Use <./how-to-guides.md>
How To Customize <./how-to-customize.md>
Troubleshooting <./troubleshooting.md>

:::
hide_directive-->