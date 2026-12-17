<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->
# Handheld User Documentation Assistant

The Handheld User Documentation Assistant is an offline assistant for maintenance manuals on
Intel® Core™ Ultra handheld devices. A field technician uploads repair manuals (PDF, DOCX or TXT)
and asks questions in plain language. The answers are numbered procedure steps with page
citations, and a citation opens the manual at the cited page with its diagrams. You choose the
model and the device (CPU, GPU or NPU) for each AI stage: LLM, embedding and reranker.

The application is built from Open Edge Platform microservices, **Chat Q&A Core** for
retrieval-augmented generation and **Metrics Manager** for platform telemetry, plus an
application Backend and touch UI. Models are downloaded once by `make prereq`; after that, all
inference runs locally, the application works offline, and data does not leave the device.

The source directory is `documentation-assistant`. Code identifiers use the short form
`doc-assistant`: the Compose project, the image and container names, and the UI package. The
app header shows the short title "Documentation Assistant".

![Ask page: a cited, step-by-step answer from an FAA handbook, with the device metrics panel showing CPU, GPU, NPU, memory and power](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/_assets/assistant-ui.jpg)

## Features

- **Grounded answers**: numbered steps, each citing the manual page that supports it. If the
  manuals do not contain the answer, the assistant says "Not found in the loaded manuals" and
  lists the closest pages.
- **Page viewer**: a citation opens the original PDF at the cited page (read-only pdf.js).
- **Library**: multi-file upload with per-file progress, enforced limits and clear rejection
  reasons. The search index is kept on disk.
- **Settings**: model and device for each stage. Applying a change restarts the answer service,
  and the previous configuration is restored if the change fails.
- **Device metrics**: live CPU, GPU, NPU, memory and power, plus the time to first token and
  the tokens/s of the last answer.
- **Benchmark, Prerequisites, Architecture and Demo pages**: the Demo page uses the
  public-domain FAA maintenance handbooks.
- **Privacy**: no outbound connections at runtime, no chat history, and no question or document
  text in logs or metrics. An optional ephemeral mode keeps the library in RAM.
- **Languages**: English and Polish UI and answers.

## Project Structure

```text
Makefile      Lifecycle targets (run `make` for the list)
AGENTS.md     AI agent context file: architecture boundaries, pins and rules
backend/      FastAPI backend: library and limits, ask pipeline with citations, settings and
              switching, metrics relay, prerequisites, architecture, demo, benchmarks; tests/
ui/           Vite + TypeScript + Lit touch UI with pdf.js; i18n en, pl; vitest and Playwright tests
compose/      compose.yaml (profiles core, bench), GPU, NPU and ephemeral overlays
config/       Pinned images, model allowlist, default settings, placement matrix, chatqna prompts,
              nginx, socket proxy, Telegraf, demo manifest, benchmark corpus
docker/       Derived chatqna-core image (NPU driver, OpenVINO 2026.5.0) and model-export image
scripts/      Make target implementations, host checks, provenance check, offline capture
eval/         Ground-truth question sets (questions and page numbers only)
tools/        Benchmark driver and report, eval validator, metrics extraction and charts,
              hardware report
docs/         User guide
third-party-programs.md  Third-party software and model notices
```

## Stack

| Service | Image | Role |
| ------- | ----- | ---- |
| Chat Q&A Core | `intel/chatqna:core_2026.3.0` base + pinned `app/` source, built as `doc-assistant/chatqna` | Ingestion, embedding, FAISS index, reranking and LLM generation |
| Metrics Manager | `intel/metrics-manager:2026.3.0` | Hardware telemetry (CPU, GPU and NPU plugins) and app KPIs |
| Backend | `doc-assistant/backend` (built from `backend/`) | Application logic; calls the microservice APIs only |
| NGINX + UI | `doc-assistant/ui` (built from `ui/`) | The only published port; serves the UI and proxies `/api` |
| Socket proxy | `nginxinc/nginx-unprivileged:1.30.6-alpine` | Allows only inspect and restart of the Chat Q&A Core container |

All images are pinned by digest in [`config/images.env`](config/images.env).

![Architecture diagram](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/_assets/architecture.svg)

The Backend never runs inference; it calls Chat Q&A Core and Metrics Manager over their APIs.
The running application also shows the detected platform and model placement on its
Architecture page. See [Architecture](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/architecture.md) for details.

## Prerequisites

| Requirement | Notes |
| ----------- | ----- |
| Ubuntu 24.04 or later | `make prereq` installs the host packages on Ubuntu. |
| Intel® Core™ Ultra with 16 GB RAM or more | The Intel GPU (`xe`/`i915`) and NPU (`intel_vpu`) are optional and are used by default when present. |
| 35 GB free disk space | Images, converted models and the search index. |
| GNU Make | `make prereq` installs Docker Engine with the Compose plugin, `python3` and `curl` when missing. |
| Internet access | Needed once, for `make prereq` and the optional `make demo-prereq`; later starts run offline. |

## Quick Start

```bash
cd soldier/applications/documentation-assistant
make prereq        # online once: host setup, .env, images, approved models, provenance check
make demo-prereq   # optional: FAA handbooks for the Demo page
make check         # prerequisites report (no network)
make run           # prints the URL, by default http://127.0.0.1:8090
make               # list all commands
```

See [Install the Application](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/install-doc-assistant.md) for proxies, optional models
and uninstalling.

## Endpoints

The application binds to `127.0.0.1` and has no authentication. For remote access, use an SSH
tunnel, and read
[Secure Configuration](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/access-application.md#secure-configuration) before you
change `BIND_ADDRESS`.

| Service | URL | Notes |
| ------- | --- | ----- |
| Touch UI | http://127.0.0.1:8090 | Served by NGINX, the only published port |
| REST API | http://127.0.0.1:8090/api/v1 | Proxied to the Backend |
| OpenAPI schema | http://127.0.0.1:8090/api/openapi.json | API reference |

## Make Targets

```text
make prereq          (network, sudo once) host setup, .env, images, approved models, launcher
make demo-prereq     (network) download and verify the FAA demo handbooks
make check           Prerequisites report and provenance check; no network
make run | stop | restart
make logs            Follow the logs (no question or document text is logged)
make benchmark       Platform metrics windows, hardware report and evaluation report in reports/
make bench-venv      (network, optional) .venv for tools/extract-metrics.py and visualize-metrics.py
make architecture    Regenerate data/host/architecture.json
make clean           Remove data, models, .env, .venv, launcher and the locally built images
make demo-clean      Remove the demo handbooks
make test            Backend pytest, UI vitest and eval set validation
make test-ui-layout  UI layout checks (Playwright)
```

## Documentation

- [User Guide](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/index.md)
- [Install the Application](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/install-doc-assistant.md)
- [Access Application User Interface](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/access-application.md)
- [Operator Guide](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/operator-guide.md)
- [Application Operations](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/application-operations.md)
- [Architecture](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/architecture.md)
- [Models](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/models.md)
- [Benchmarks and Evaluation](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/benchmarks.md)
- [Limits and Known Limitations](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/limits.md)
- [Privacy and Data Handling](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/privacy.md)
- [Release Notes](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/release-notes.md)

Demo handbooks: FAA maintenance handbooks, U.S. Government works (public domain), downloaded by
`make demo-prereq` and not part of this repository.

The application is licensed under [Apache 2.0](../../../LICENSE); models are downloaded from their
publishers under their own licenses (see [Models](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/models.md)). See
[CONTRIBUTING.md](../../../CONTRIBUTING.md) for contributions and [SECURITY.md](../../../SECURITY.md) to report a
vulnerability. The application is intended for reference and demonstration on a single-user,
offline device, not for production environments.
