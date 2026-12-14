<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Install and start the Handheld Multi-Modal application with the OpenEdge CLI or Make, verify the installation, and stop or remove the application.
   :keywords: Handheld Multi-Modal, install, openedge-cli, Make, prerequisites, deployment options, verification
```
hide_directive-->

# Install Handheld Multi-Modal Application

This guide provides instructions on how to deploy the Handheld Multi-Modal application with
custom settings on a local machine.

## Prerequisites

| Requirement | Notes |
| ----------- | ----- |
| Intel® Core™ Ultra processor with integrated GPU and NPU | Drivers must expose `/dev/dri/renderD128` (GPU) and `/dev/accel/accel0` (NPU). |
| Docker Engine and Docker Compose 2.24.4 or later | [Install guide](https://docs.docker.com/engine/install/). Use `docker compose` (space), not `docker-compose` (hyphen). The user must be able to run `docker` without `sudo`. |
| GNU Make, Bash, Python 3.11 or later, curl, OpenSSL | Standard Linux utilities used by the Makefile. |
| Disk space and Internet access for the first start | The first start downloads several GB of container images and models. Once all dependencies are downloaded, the application can run in offline mode. |

The Makefile detects the GPU, NPU, and asset-directory group IDs separately; they do not need
to match.

## Install the Application

> [!TIP]
> Optionally, export a Hugging Face token. The configured models are public and do not require
> it; a token only helps when Hugging Face rate-limits anonymous downloads. Do not store the
> token in configuration files or commit it to version control. Do not store:
>
> ```bash
> export HF_TOKEN=hf_...
> ```

Now, install the application:

```bash
curl -fsSL https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/refs/heads/main/frameworks/oep-installer-cli/rendered/openedge-cli-federal-aerospace | bash -s -- install handheld_multi_modal
```

After the first run, the installer saves itself as `~/.local/bin/openedge-cli`. Open a new
shell (or add `~/.local/bin` to `PATH`) and call `openedge-cli` directly for the remaining steps.
After the installation is done, start the application by running:

```bash
openedge-cli start handheld_multi_modal
```

`openedge-cli start` starts the
application with looping demo camera feeds, downloads the demo videos, and waits until the
application is ready.

> [!NOTE]
> `openedge-cli start` passes `CONFIRM=yes`, which accepts the third-party licenses listed in
> [third-party-components.spdx](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/handheld-multi-modal/third-party-components.spdx) without a prompt. Review
> them before you start. The first start can take up to 90 minutes to download and convert
> models.

## Start with Make

The installer places the application in
`~/.local/open-edge-platform/handheld-multi-modal/handheld-multi-modal`. You can also start
it directly from that directory:

```bash
cd ~/.local/open-edge-platform/handheld-multi-modal/handheld-multi-modal
make demo-up
```

`make demo-up` downloads the demo videos and waits until both demo cameras produce detections
and annotated video, printing progress every 30 seconds.

> [!NOTE]
> The first start prompts you to accept third-party licenses from [third-party-components.spdx](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/handheld-multi-modal/third-party-components.spdx)
> (pass `CONFIRM=yes` to skip) and can take up to 90 minutes to download and convert models.

## Custom Deployment Options

From `~/.local/open-edge-platform/handheld-multi-modal/handheld-multi-modal`, run `make` to
list all commands, or use:

| Command | Purpose |
| ------- | ------- |
| `make demo-up CAMERAS=1` | Start with a single demo camera |
| `make demo-up TTS_DEVICE=GPU` | Run text-to-speech on the GPU instead of the CPU |
| `make up` | Start without cameras (see [Adding Cameras](access-application.md#adding-cameras)) |
| `make demo-mission` | Load the synthetic example mission document |

## Verify the Installation

Show the services and per-camera feed health:

```bash
make status
```

Run the read-only readiness check. It verifies images, models, and demo videos and, once the
application is started, that every service answers, each enabled camera produces detections
and annotated video, and the language and speech models respond. Each failing item names the
command that fixes it:

```bash
make check
```

Then open the operator console as described in
[Access Application User Interface](access-application.md).

## Stop and Remove the Application

With the installer:

```bash
openedge-cli stop handheld_multi_modal      # runs make demo-stop; nothing is deleted
openedge-cli remove handheld_multi_modal    # runs make clean-demo and make clean-all CONFIRM=yes
```

`openedge-cli remove` deletes the demo videos and running containers, all history, downloaded
models, caches, and TLS keys, and then removes the application directory. Container images
remain on the machine.

From the application directory:

```bash
make stop                           # stop every service; nothing is deleted
make demo-stop                      # stop every service; nothing is deleted; Stops all additional resources used by `demo-up`
make down                           # remove containers; keep models, history, and TLS keys
make clean-all CONFIRM=yes          # also delete history, downloaded models, caches, and TLS keys
```

See [Application Operations](application-operations.md) for all lifecycle commands, offline
installation on other devices, and model changes.
