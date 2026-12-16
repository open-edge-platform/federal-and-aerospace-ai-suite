<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Install the Handheld User Documentation Assistant on a local machine, review the prerequisites and deployment options, verify the installation, and stop or remove the application.
   :keywords: install, prerequisites, make prereq, make check, make run, Docker Compose, Intel GPU, Intel NPU, OpenVINO, models, warm-up
```
hide_directive-->

# Install Handheld User Documentation Assistant

This guide provides instructions on how to deploy the Handheld User Documentation Assistant on
a local machine. Installation needs network access once. After that, the application runs
without a network.

## Prerequisites

| Requirement | Notes |
| ----------- | ----- |
| Intel® Core™ Ultra processor, 16 GB RAM or more | 12 GB works with small libraries. `make check` reports the memory. |
| Ubuntu 24.04 or later | `make prereq` installs the host packages on Ubuntu only. Other Linux distributions work if the items below are installed by hand. |
| Docker Engine 24 or later with the Compose v2 plugin | Installed by `make prereq` from download.docker.com when missing. Your user is added to the `docker` group. Membership of the `docker` group is equivalent to root access on the host (see step 1 below). |
| GNU Make, Bash, Python 3.12 or later with `venv`, curl | `make` must be present; `make prereq` installs the rest. |
| `sudo`, once | Only for the host steps that are still missing (apt, Docker, `usermod`). |
| 35 GB free disk space | Images about 4 GB; models about 14 GB (Gemma 4 E2B snapshot about 10 GB plus its INT4 OpenVINO™ Intermediate Representation (IR) about 4 GB); about 10 GB more while the LLM is exported; demo handbooks about 0.4 GB. With an NPU, each seeded NPU-capable LLM also gets an NPU export (Gemma 4 E2B about 4.1 GB, Phi-3.5-mini about 1.9 GB). |
| Intel GPU (optional) | `xe` or `i915` driver. Default device for the LLM. Without it, GPU placements are not offered. |
| Intel NPU (optional) | `intel_vpu` driver (`/dev/accel/accel*`). Default device for the embedding and reranker. Without it, NPU placements are not offered. |

GPU and NPU kernel drivers are not installed by `make prereq`: Ubuntu ships `xe`/`i915` and
`intel_vpu`, and the compute runtime is inside the containers. The Chat Q&A Core image includes
the NPU user-space driver (linux-npu-driver v1.39.1 with the Level Zero loader) and OpenVINO™
2026.5.0. The NPU firmware comes from the host (`linux-firmware`); the stock Ubuntu 24.04
firmware works on Intel® Core™ Ultra Series 3 chips.

## Install the Application

Run the commands from the `documentation-assistant` directory:

```bash
make prereq        # online once: host setup, .env, images, approved models, provenance check
make demo-prereq   # optional: FAA handbooks for the Demo page (about 400 MB)
make check         # prerequisites report, no network
make run           # prints the URL, by default http://127.0.0.1:8090
```

`make prereq` runs these steps. Each step is skipped when it is already done:

1. **Host setup** (`scripts/host-setup.sh`) — installs `ca-certificates curl gnupg make python3`,
   Docker Engine with the Compose plugin, and adds your user to the `docker` group and to the
   groups that own `/dev/dri/renderD*` and `/dev/accel/accel*`. With `https_proxy` set, a Docker
   daemon proxy drop-in is written on a fresh install. Membership of the `docker` group is
   equivalent to root access on the host: any process of that user can start privileged
   containers. Use a dedicated device account, and remove the user from the group
   (`sudo gpasswd -d $USER docker`) if the application is uninstalled.
2. **Images** — pulls the pinned base images and builds the application images.
3. **Models** — downloads the approved models at pinned revisions (`config/models.yaml`) and
   converts them to OpenVINO™ IR:
   - the default LLM, `google/gemma-4-E2B-it`, is exported by `scripts/export_model.py` as a
     text-only IR with Neural Network Compression Framework (NNCF) INT4_ASYM weights (about a
     minute);
   - the default embedding, `google/embeddinggemma-2`, is exported in a separate model-export
     image run without network (`docker/model-export.Dockerfile`) and checked against
     sentence-transformers;
   - the reranker and the optional models are converted by the Chat Q&A Core export path;
   - with an NPU present, each seeded LLM with an NPU placement also gets an INT4 channel-wise
     export in `<model>/npu/`.

   The result is recorded in `data/chatqna/model_cache/models.lock.json`, and the provenance
   check verifies every model against the allowlist (see [Models](./models.md)).
4. **Default devices** — checks which devices the Chat Q&A Core image sees (a one-off container
   without network) and writes the default device of each stage to `.env`.
5. **Warm-up** — starts Chat Q&A Core once with these devices and stops it when it is ready.
   The compiled models are kept in `data/chatqna/model_cache/`, so the first `make run` does not
   compile them again. This matters most on the NPU.
6. **Launcher** — installs the **Handheld User Documentation Assistant** desktop entry
   (`scripts/launch.sh`).

> [!NOTE]
> If the `docker` group is new for your session, `make prereq` stops after the host setup. Log
> out and back in (or run `newgrp docker`), then run `make prereq` again.

| Variable in `.env` | Default |
| --- | --- |
| `DEFAULT_LLM_DEVICE` | GPU, else CPU |
| `DEFAULT_EMBEDDING_DEVICE` | NPU, else GPU, else CPU |
| `DEFAULT_RERANKER_DEVICE` | NPU, else GPU, else CPU |

Values already in `.env` are kept. To detect the devices again, delete these lines and run
`make prereq` again.

## Custom Deployment Options

| Option | Purpose |
| ------ | ------- |
| `make prereq EXTRA_MODELS=microsoft/Phi-3.5-mini-instruct,Intel/neural-chat-7b-v3-3,mistralai/Mistral-7B-Instruct-v0.3` | Also seed the alternative LLMs. Add `ibm-granite/granite-embedding-125m-english` for the previous embedding. |
| `make prereq SKIP_WARMUP=1` | Skip the warm-up. The first start then compiles the models for the configured devices. |
| `make prereq WARMUP_TIMEOUT=3600` | Warm-up time limit in seconds (default 1800). |
| `make run EPHEMERAL=1` | Keep the library and database in RAM only; wiped on `make stop` (see [Privacy and Data Handling](./privacy.md)). |
| `http_proxy`, `https_proxy` in the shell | Behind a proxy. They are passed to the image builds and the model download only. |

## Verify the Installation

Run the read-only prerequisites report. It checks the devices, drivers, Docker, images, models,
and their revisions, and runs the provenance check. It makes no network calls, and each problem
names the fix:

```bash
make check
```

Then start the application and open the printed URL as described in
[Access Application User Interface](./access-application.md):

```bash
make run
```

Chat Q&A Core loads the models in the background (about a minute on the CPU). The header shows
the state until the answer service is ready.

## Stop and Remove the Application

```bash
make stop         # stop every service; nothing is deleted
make demo-clean   # remove the demo handbooks
make clean        # remove data/ (library, database, models, metrics), .env, .venv, launcher and app images
```

`make clean` keeps Docker, drivers, group memberships, and the pulled base images. Remove the
base images listed in `config/images.env` with `docker image rm` if you no longer need them.

See [Application Operations](./application-operations.md) for all lifecycle commands, model
changes, and troubleshooting.
