# Handheld Multi-Modal Application

The Handheld Multi-Modal application is a multi-modal AI operator console for handheld
deployment scenarios, optimized for Intel® edge hardware. It combines live camera analytics,
evidence search, mission documents, rule-based alerts, and voice interaction in a
single browser UI that runs entirely on the device.

The application is built from published container images from Open Edge Platform,
open source media and messaging components, and an
application Backend with a browser UI. Video analytics run on the NPU, the language and
speech-to-text models run on the GPU, and text-to-speech runs on the CPU. Models and
dependencies are downloaded from the Internet on the first start. After that, all
inference runs locally and data does not leave the device.

![Operator console: live camera with detection boxes, object tracks with evidence images, open alerts, model placement, and resource telemetry with per-service CPU and memory use](../_assets/operator-ui.jpg)

The application is deployed on top of the Open Edge Platform Infrastructure software - an edge
computing platform, which enables hardware acceleration capabilities. See
[Infrastructure Setup](../infrastructure-setup.md) for build and provisioning steps.

## Deployment and Usage

Follow these steps to deploy and use the application:

1. [Install Handheld Multi-Modal Application](./install-multimodal.md) — Download and deploy the application stack.
2. [Access Application User Interface](./access-application.md) — Open the operator console locally or through an SSH tunnel.
3. [How to Use](./how-to-use.md) — Use cameras, evidence, the assistant, mission documents, alerts, and voice.
4. [Lifecycle and Troubleshooting](./lifecycle-and-troubleshooting.md) — Start and stop commands, readiness checks, offline copy to other devices, troubleshooting, and tests.
5. [How to Customize](./how-to-customize.md) — Change the detector device and model, tune the assistant, describe cameras, and set mission limits.

## Features

- **Live cameras** — YOLO26s INT8 object detection (NPU) and tracking, annotated WebRTC
  video, and cropped evidence images per tracked object. Cameras are added, renamed, and
  removed from the console.
- **History** — browse recorded tracks and ask questions such as "how many people on
  camera 2 in the last ten minutes?".
- **Mission** — upload PDF or DOCX orders; the Mission Brief and answers are produced by
  `Intel/neural-chat-7b-v3-3` (GPU) through the Chat Q&A microservice.
- **Alerts** — operator rules ("appears", "stays too long", optional zones) dispatched by
  the Alert Agent and spoken by SpeechT5.
- **Voice** — push-to-talk questions transcribed by Whisper-medium (GPU) and spoken answers.
- **Resources** — CPU, memory, GPU, NPU, power, and per-service telemetry.

## Architecture

![Handheld Multi-Modal architecture](../_assets/architecture.svg)

The diagram groups services into lanes: video, events and evidence, Open Edge Platform AI
services, and the operator and application side. Blue boxes are unmodified Open Edge Platform
microservices with the endpoints this application calls (linked in [Components](#components)), grey boxes are open-source
infrastructure, and the teal boxes are the application's own Backend and UI. Line colors show the
protocol: RTSP video, WebRTC, MQTT events, evidence images on a shared volume, and HTTPS, REST,
or SSE.

## Application pipeline overview

The application has four data paths. Intel Open Edge Platform components are in bold and link to their documentation. Each diagram highlights one path on the architecture
diagram. To follow them interactively, open `/architecture.html` on the running application and
select a flow.

### Live video

Cameras publish RTSP to MediaMTX. The [**DL Streamer Pipeline Server**](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/index.html) pulls the clean stream, runs
YOLO26s detection and tracking, and publishes annotated video back to MediaMTX over WebRTC
(WHIP). The browser plays it directly from MediaMTX (WHEP).

![Live video flow](../_assets/architecture-flow-video.svg)

### Detection to alert

The [**Pipeline Server**](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/index.html) publishes every tracked object over MQTT and saves an evidence crop to a
shared volume. The Backend applies the operator's alert rules, records incidents, and sends
alerts to the [**Alert Agent**](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/alert-agent-service/index.html) for rule-based dispatch, with no LLM in the alert path. When a rule
speaks, [**Text To Speech**](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/text-to-speech/index.html) produces the audio. The browser receives the alert, image, and speech
over SSE.

![Detection to alert flow](../_assets/architecture-flow-alert.svg)

### Voice question

Push-to-talk audio goes from the browser to the Backend, which transcribes it with [**Audio Analyzer**](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/audio-analyzer/index.html). Camera and history questions are answered from the Backend's detection records;
general and mission questions go to [**Chat Q&A**](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/chat-question-and-answer-core/index.html). The answer is shown and spoken with Text To
Speech.

![Voice question flow](../_assets/architecture-flow-voice.svg)

### Mission question

The operator uploads a PDF or Word document. The Backend validates it and sends it to [**Chat Q&A**](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/chat-question-and-answer-core/index.html),
which indexes it. Each question is answered from the most relevant passages. Chat Q&A keeps no
conversation, so the Backend adds the previous mission turn for follow-up questions.

![Mission question flow](../_assets/architecture-flow-mission.svg)

## Components

| Service | Image | Role |
| ------- | ----- | ---- |
| [DL Streamer Pipeline Server](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/index.html) | `intel/dlstreamer-pipeline-server` | Detection, tracking, annotated WebRTC, MQTT events, evidence crops |
| [Chat Q&A Core](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/chat-question-and-answer-core/index.html) | `intel/chatqna` (OpenVINO runtime) | Mission documents and assistant answers |
| [Audio Analyzer](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/audio-analyzer/index.html) | `intel/audio-analyzer` | Speech-to-text (Whisper-medium, GPU) |
| [Text To Speech](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/text-to-speech/index.html) | `intel/text-to-speech` | Spoken alerts and answers (SpeechT5) |
| [Alert Agent](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/alert-agent-service/index.html) | `intel/alert-agent-service` | Rule-mode alert dispatch, no LLM in the alert path |
| [Metrics Manager](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/metrics-manager/index.html) | `intel/metrics-manager` | Hardware telemetry |
| [Model Download](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/model-download/index.html) | `intel/model-download` | Prepares the YOLO26s OpenVINO™ IR on the first start |
| MediaMTX | `bluenviron/mediamtx` | RTSP input, WHIP/WHEP relay |
| Coturn | `coturn/coturn` | Loopback-only TURN relay for tunnelled browsers |
| Mosquitto | `eclipse-mosquitto` | MQTT between the pipeline server and the Backend |
| NGINX | `nginx` | TLS reverse proxy on `127.0.0.1:8443` |
| FFmpeg | `bluenviron/mediamtx` | Demo camera publishers only |
| Backend and UI | `handheld/backend` (built locally) | Application logic; calls stock microservice APIs only |

Open Edge Platform services use unmodified published container images. Exact image tags are pinned in
[`compose/handheld-multi-modal.yaml`](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/release-2026.3.0/handheld-multi-modal/compose/handheld-multi-modal.yaml).

Model sources and licenses are listed in
[third-party-components.spdx](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/release-2026.3.0/handheld-multi-modal/third-party-components.spdx).

<!--hide_directive
:::{toctree}
:hidden:

Install Handheld Multi-Modal Application <./install-multimodal.md>
Access Application User Interface <./access-application.md>
How to Use <./how-to-use.md>
Lifecycle and Troubleshooting <./lifecycle-and-troubleshooting.md>
How to Customize <./how-to-customize.md>

:::
hide_directive-->
