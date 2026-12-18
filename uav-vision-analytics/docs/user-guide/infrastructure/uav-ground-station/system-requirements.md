<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# System Requirements

This section provides the software, network, and optional hardware requirements for the machine
that runs the UAV Ground Station. The ground station is a viewer: it runs on a machine separate
from the UAV host, for example a ground-station laptop, and does not run the detection or
captioning models of UAV Vision Analytics.

## Supported Platforms

**Operating Systems**

- Ubuntu 24.04 LTS (required by the [Installation on Ubuntu](./installation-on-ubuntu.md) path)

## Minimum Requirements

| Component       | Requirement                                                      |
| --------------- | ---------------------------------------------------------------- |
| Processor       | Intel® Core™ Ultra Processor Series 3                            |
| Memory          | 32 GB                                                            |
| Disk Space      | 128 GB                                                           |
| GPU/Accelerator | Integrated GPU for the VSS search overlay and utilization charts |
| NPU             | For the VSS search overlay and utilization charts                |

## Software Requirements

**Required Software**:

- Docker with the Compose plugin (`docker compose`)
- `make`
- Git, or `curl` and `unzip` to download the release package
- `openssl` (used by `make init` to generate the VSS overlay credentials)
- A web browser that supports WebRTC (WHEP) video playback

> [!NOTE]
> The OEP CLI Installer installs Docker, Git, Make, and the video utilities if they are missing.

## Hardware Requirements

The base dashboard (`make up`) does not need an accelerator. An Intel® GPU or NPU is optional:

- `make init` detects them under `/dev/dri/` and `/dev/accel/` and passes them to the
  `gs-metrics-manager` container, so the dashboard can show the utilization of this machine.
  Without them, the GPU and NPU utilization of this machine is not reported.
- The optional VSS search overlay (`make up-vss`) runs indexing, object detection, and query
  embedding on the CPU by default. You can run them on the GPU or NPU with
  `make up-vss DEVICE=GPU|NPU|all`, see [Get Started](../../uav-ground-station/get-started.md#vss-search).

## Network Requirements

- Network access from this machine to a UAV host that runs
  [UAV Vision Analytics](../uav-vision-analytics/installation-on-ubuntu.md). The dashboard pulls the
  REST API (HTTPS, `443`), MQTT captions (`1883`), and RTSP video (`8555`) of that host.
- Free ports on this machine: the dashboard (`8080`), the WebRTC relay (`8889`, `8189`), and, for
  the VSS overlay, the VSS pipeline manager (`3001`). `make up` and `make up-vss` move a port that is
  already in use to the next free one.
- Internet access (or a [configured proxy](./installation-on-ubuntu.md#proxy-configuration-optional)) on first start, to pull the container images and, for
  the VSS overlay, to download the embedding and detection models.

## Validation

- Ensure all dependencies are installed and configured before proceeding to
  [Installation on Ubuntu](./installation-on-ubuntu.md) or the manual
  [Get Started](../../uav-ground-station/get-started.md) guide.
