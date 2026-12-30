# UAV Ground Station Application

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/tree/main/uav-ground-station">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/uav-ground-station/README.md">
     Readme
  </a>
  <a class="icon_download" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/releases">
     Download Package
  </a>
</div>
hide_directive-->

UAV Ground Station is a browser dashboard that runs on a separate machine and shows the live video,
scene captions, and host utilization of one or more UAV Vision Analytics hosts. It can optionally add
Live Natural Language Search over the camera footage, and it builds Flight Summary reports from the
scene captions.

Pair it with a UAV host running the
[UAV Vision Analytics](../uav-vision-analytics/index.md)
application.

## Components

The ground station uses these Open Edge Platform (OEP) components.

| Component | Role | API | KPIs |
| --------- | ---- | --- | ---- |
| [Metrics Manager](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/metrics-manager/index.html) | Reports the utilization of the ground-station machine | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/metrics-manager/api-reference.html) | CPU, GPU, and NPU utilization charts in the dashboard |
| [Video Search and Summarization](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/video-search-and-summarization/index.html) | Live Natural Language Search over the camera footage | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/video-search-and-summarization/api-reference.html) | — |
| [Multimodal Embedding Serving](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/multimodal-embedding-serving/index.html) | Creates the embeddings for search (search overlay) | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/multimodal-embedding-serving/api-reference.html) | — |
| [Multimodal Data Preparation](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/multimodal-data-preparation/index.html) | Prepares the frames for indexing (search overlay) | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/multimodal-data-preparation/api-reference.html) | — |
| [Vector Retriever](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/vector-retriever/index.html) | Retrieves matching footage from the vector database (search overlay) | [API](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/vector-retriever/api-reference.html) | — |
| [Agent Skills](https://docs.openedgeplatform.intel.com/dev/OEP-articles/agent-skills/index.html) | Lets a coding agent deploy and tune the application from natural-language prompts; see [Agent SKILLs](../agents.md) | — | — |

## Documentation

- [Installation on Ubuntu](../infrastructure/uav-ground-station/installation-on-ubuntu.md): install and start the ground station on Ubuntu 24.04
  with the OEP CLI Installer.
- [Get Started](./get-started.md): deploy the ground station, connect a UAV host, and use VSS search,
  multiple UAVs, and Flight Summary.
- [Configuration](./configuration.md): every `.env` variable and the backend route reference.
- [Query UAV Footage with a Hermes Agent](./hermes-agent.md): ask about the cameras and footage in plain
  language with a Hermes agent.
- [Release Notes](./release-notes.md): what each version adds, with known issues.

<!--hide_directive
:::{toctree}
:hidden:

Get Started <./get-started.md>
Configuration <./configuration.md>
Query UAV Footage with a Hermes Agent <./hermes-agent.md>
Release Notes <./release-notes.md>

:::
hide_directive-->
