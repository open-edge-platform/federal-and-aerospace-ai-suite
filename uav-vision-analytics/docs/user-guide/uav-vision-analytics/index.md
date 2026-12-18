# UAV Vision Analytics Application

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/tree/main/uav-vision-analytics">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/uav-vision-analytics/README.md">
     Readme
  </a>
  <a class="icon_download" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/releases">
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

| Component | Role | API | KPIs |
| --------- | ---- | --- | ---- |
| RTSP / Video File / Live Camera Streams | Input video source — UAV camera feed, a recorded video file, or a simulated RTSP stream | — | — |
| MAVLink UAV Telemetry | Telemetry input — GPS, altitude, speed, and heading received from the flight controller over UDP | — | — |
| [DL Streamer Pipeline Server](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/dlstreamer-pipeline-server/index.html) (CPU / GPU / NPU) | Core inference engine — runs YOLO11s object detection and the optional VLM captioning, and renders the telemetry overlay on each frame | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/dlstreamer-pipeline-server/api-reference.html) | Stream density at a target frame rate: [UAV benchmarks](../benchmarking/run-uav-benchmarks.md) |
| [DL Streamer](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/dlstreamer/index.html) | GStreamer-based video analytics that the pipelines use for inference and overlays | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/dlstreamer/api_ref/api_reference.html) | Pipeline throughput and latency: [Edge Workloads and Benchmarks](../benchmarking/run-edge-benchmarks.md) |
| [OpenVINO™ Toolkit](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/OpenVINO.html) | Runs the detection and captioning models on the CPU, GPU, and NPU | [API](https://docs.openvino.ai/2026/api/api_reference.html) | Inference throughput: [Edge Workloads and Benchmarks](../benchmarking/run-edge-benchmarks.md) |
| [Metrics Manager](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/metrics-manager/index.html) | Collects CPU, GPU, NPU, and memory utilization | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/metrics-manager/api-reference.html) | Utilization and power during a benchmark: [UAV benchmarks](../benchmarking/run-uav-benchmarks.md) |
| [Agent Skills](https://docs.openedgeplatform.intel.com/dev/OEP-articles/agent-skills/index.html) | Lets a coding agent deploy and tune the application from natural-language prompts; see [Agent SKILLs](../agents.md) | — | — |
| RTSP Stream with Detection & Telemetry Overlay | Annotated output stream — processed video with bounding boxes and telemetry overlay, served over RTSP | — | — |

Other OEP libraries that fit a UAV application, but are not part of the shipped pipelines:
[Semantic Compression Toolbox with Adaptive Rate (STAR)](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/star/index.html)
compresses images semantically for a bandwidth-limited link between the UAV and the ground, and
[Geti™](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/geti.html) trains a custom detector
with little data.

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

Alternatively, on an Ubuntu 24.04 target, use [Installation on Ubuntu](../infrastructure/uav-vision-analytics/installation-on-ubuntu.md)
to install and start the application with the OEP CLI Installer in place of step 1.

<!--hide_directive
:::{toctree}
:hidden:

Install UAV Vision Analytics <./install-uav-app.md>
How To Use <./how-to-guides.md>
How To Customize <./how-to-customize.md>
Troubleshooting <./troubleshooting.md>

:::
hide_directive-->