<!--hide_directive
```{eval-rst}
.. meta::
   :description: Learn how a Time-Sensitive Networking (TSN) switch keeps AI video workloads deterministic while the network is flooded with background traffic.
   :keywords: deterministic threat detection, Time-Sensitive Networking, TSN, IEEE 802.1Qbv, Time-Aware Shaper, Scenescape, MQTT, latency, HOTA
```
hide_directive-->

# Deterministic Threat Detection with Time-Sensitive Networking (TSN) - Preview

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/tree/release-2026.3.0/deterministic-threat-detection">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/release-2026.3.0/deterministic-threat-detection/README.md">
     Readme
  </a>
  <a class="icon_download" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/releases">
     Download Package
  </a>
</div>
hide_directive-->

The Deterministic Threat Detection application shows how a TSN switch keeps AI video
workloads deterministic while the network is flooded with background traffic.
The application uses an IEEE 802.1Qbv Time-Aware Shaper (TAS), which confines the background
load to its own time slot, so the camera traffic keeps its low latency and the tracking
quality remains stable.
The application provides one web dashboard that you use to run two use cases:

| Use case         | What it shows                                                  | Metric                                                                                          |
| ---------------- | -------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| **1 - Latency**  | Two cameras run AI inference and publish the results over MQTT | One-way network latency per message                                                             |
| **2 - Tracking** | Scenescape fuses two camera views into tracked people          | Live Higher Order Tracking Accuracy (HOTA) score (test videos) or tracker rate (Basler cameras) |

A slider injects User Datagram Protocol (UDP) load of up to 1 Gbit/s from a fourth machine.
A toggle enables the TAS on the switch. With the shaper off, the load starves both use cases;
with it on, they are unaffected.

![Dashboard: use case 1](./_assets/uc1-latency.gif)

![Dashboard: use case 2](./_assets/uc2-tracking-video.gif)

## Components

The application uses these Open Edge Platform (OEP) components.

| Component | Role | API | KPIs |
| --------- | ---- | --- | ---- |
| [DL Streamer Pipeline Server](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/index.html) | Runs the camera inference pipelines and publishes the detections over MQTT | [API](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer-pipeline-server/api-reference.html) | One-way network latency per message (use case 1), shown on the dashboard |
| [DL Streamer](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer/index.html) | GStreamer-based video analytics that the pipelines use for inference | [API](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/dlstreamer/api_ref/api_reference.html) | Pipeline throughput and latency: [Edge Workloads and Benchmarks](../benchmarking/run-edge-benchmarks.md) |
| [SceneScape](https://docs.openedgeplatform.intel.com/2026.3/scenescape/index.html) | Fuses the two camera views into tracked people (use case 2); its [Scene Controller](https://docs.openedgeplatform.intel.com/2026.3/scenescape/microservices/controller/controller.html) combines and tracks the detections | [API](https://docs.openedgeplatform.intel.com/2026.3/scenescape/api-reference.html) | HOTA score or tracker rate (use case 2), shown on the dashboard |
| [Metrics Manager](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/metrics-manager/index.html) | Collects the hardware utilization of the machines | [API](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/metrics-manager/api-reference.html) | CPU, GPU, and NPU utilization: [Edge Workloads and Benchmarks](../benchmarking/run-edge-benchmarks.md) |
| [Agent Skills](https://docs.openedgeplatform.intel.com/2026.3/OEP-articles/agent-skills/index.html) | Lets a coding agent deploy and tune the application from natural-language prompts; see [Agent SKILLs](../agents.md) | — | — |

## Learn More

- [System requirements](../infrastructure/system-requirements.md)
- [Get started](./get-started.md)
  - [First-time setup](./get-started/first-time-setup.md)
- [How-to guides](./how-to-guides.md)
- [Release notes](./release-notes.md)
- [Edge Workloads and Benchmarks](../benchmarking/run-edge-benchmarks.md)

<!--hide_directive
:::{toctree}
:hidden:

./get-started.md
./how-to-guides.md
Release Notes <./release-notes.md>

:::
hide_directive-->
