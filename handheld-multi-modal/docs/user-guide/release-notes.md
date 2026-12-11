<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Release Notes: Handheld (Soldier System) Blueprint

## Version 2026.3.0

**Release Date**: December 10, 2026

The Handheld Multi-Modal Application is rebuilt as a localhost-only operator console that
fuses live video analytics, telemetry, speech, and a local language model on a single device.
All services are Open Edge Platform microservices orchestrated by Docker Compose and a Make
lifecycle.

Note that Visual Pipeline and Platform Evaluation Tool (ViPPET), is no longer integrated with
the blueprint. To perform benchmarking, you have to install it separately, following the
[ViPPET installation guide](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/visual-pipeline-and-platform-evaluation-tool/get-started/installation.html)

**New**:

- Operator console on <https://localhost:8443/> with live annotated cameras over WebRTC,
  searchable detection history and evidence images, mission documents, alerts, voice
  questions and spoken answers, and resource monitoring.
- YOLO26s INT8 detection in Deep Learning Streamer Pipeline Server on a Neural Processing Unit
  (NPU, default), GPU, or CPU, with verified model digests.
- Chat Q&A assistant grounded in detection history, telemetry, and uploaded mission documents.
- Speech input with Audio Analyzer (Whisper) and spoken answers with Text To Speech (SpeechT5).
- Alert rules evaluated by Alert Agent Service and platform metrics from Metrics Manager.
- Cameras added at runtime from the console: network RTSP cameras or local publishers.
- Demo mode (`make demo-up`) with checksum-pinned sample videos and an example mission.
- Readiness check (`make check`) and offline copy to other devices (`make bundle`,
  `make bundle-load`).
- Bundled AI agent skills in `.agents/skills`.
- Performance tab: time to alert, time to spoken answer, camera frames/s, answer speed and peak
  memory, plus one tile each for Chat Q&A, Audio Analyzer and Text To Speech. Values are
  described, not graded against targets. Service tile headlines are measured by the Handheld
  (end to end, including queue wait); values a service reports through Metrics Manager appear
  in Details.

**Removed**:

- OpenVINO™ Model Server, Open WebUI, and the Grafana dashboard used by the previous version.


**Known issues and limitations**:

- All ports bind to `127.0.0.1` and the console has no authentication. Remote access is
  supported only through an SSH tunnel.
- The first start downloads and converts models and can take up to 90 minutes.
- The Backend container runs as root to manage its crop store; Compose drops its capabilities.
- The demo camera publisher uses a third-party FFmpeg container image. The user pulls this image,
  and the application does not redistribute it.

## Version 2026.2.1

**Release Date**: September 10, 2026

**New**:

- Added new Single Pane Page on port :443 and moved ViPPET to port :1443.
- Updated ViPPET to latest available version.
- Security hardening.

**Known issues and limitations**:

- When the virtual function is used for GPU, metrics in the
  Visual Pipeline and Platform Evaluation Tool are not available. The metrics are exposed
  correctly when the physical function is used.
- Users may receive pop-up notifications prompting them to upgrade from Ubuntu 24.04 LTS to
  Ubuntu 26.04.1 LTS. Follow the
  [Troubleshooting guide](./infrastructure/troubleshooting.md) to disable this.

## Version 2026.1.2

**Release Date**: June 17, 2026

Initial release (preview) version of the application and the Infrastructure blueprint.
The application is optimized for AI inference on portable devices, focusing on SWaP-C
compliance (Size, Weight, Power, and Cost).

**New**:

The application introduces the following features:

- Deployment on top of Edge Node Infrastructure software, an edge computing platform that enables hardware acceleration capabilities (see [Infrastructure Setup](./infrastructure-setup.md))
- Text and audio modality support through Conversational Agent exposed via Chat UI that is backed by LLM served by OpenVINO Model Server
- Audio modality support through Speech To Text Service (Whisper)
- Visual modality support through [Visual Pipeline and Platform Evaluation Tool](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/visual-pipeline-and-platform-evaluation-tool/index.html).
- Insight into application and platform metrics through the Observability Dashboard

**Known issues and limitations**:

- When the virtual function is used for GPU, metrics in the Visual Pipeline and Platform Evaluation Tool are not available. The metrics are exposed correctly when the physical function is used.
- The version of Visual Pipeline and Platform Evaluation Tool used in the Handheld Multi-Modal Application does not fully support pipelines that utilize Hugging Face models requiring access approval and downloading via an access token. As a result the Video Summarization VLM pipeline is not available in the preview release.
- Ubuntu ISO file download status is not known on build failure.
- Starting too many pipelines may lead to system overload, which results in "Pipeline run error" message in ViPPET.
- After long conversation in OpenWeb UI, `OpenVINO/Phi-3.5-mini-instruct-int4-ov` model can start responding in gibberish output instead of logical language. To fix issue, start a new session in OpenWeb UI.
- It is not possible to select historical metrics in Grafana despite having a timepicker. Dashboards only show live metrics that are stored in buffer, which can contains metrics from last ~5 minutes.
- Grafana metric for Whisper only appear after whole file is processed instead of appearing in realtime. Whisper itself is working as expected and performs speech-to-text in realtime, which is visible on Whisper's page.
- [FIXED] Incorrect power readings may occur on The Infrastructure Blueprint images built with
  6.18-intel kernel, resulting in spurious analytic data.
