<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Get an overview of the Handheld User Documentation Assistant, an offline assistant that answers questions from maintenance manuals with page citations.
   :keywords: documentation assistant, handheld, maintenance manuals, retrieval-augmented generation, Chat Q&A Core, Metrics Manager, offline, citations
```
hide_directive-->

# Handheld User Documentation Assistant

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/tree/main/soldier/applications/documentation-assistant">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/soldier/applications/documentation-assistant/README.md">
     Readme
  </a>
</div>
hide_directive-->

The Handheld User Documentation Assistant is an offline assistant for maintenance manuals on
Intel® Core™ Ultra handheld devices. A field technician uploads repair manuals (PDF, DOCX, or
TXT) and asks questions in plain language. The answers are numbered procedure steps with page
citations, and a citation opens the manual at the cited page with its diagrams.

The application is built from Open Edge Platform microservices, Chat Q&A Core for
retrieval-augmented generation (RAG) and Metrics Manager for platform telemetry, with an
application Backend and a touch UI on top. By default the LLM runs on the GPU and the embedding
and reranker models run on the NPU. Models are downloaded once by `make prereq`. After that, all
inference runs locally, the application works without a network, and data does not leave the
device.

![Ask page: a question about tying down a small aircraft answered as numbered steps with page citations, and the device metrics panel with CPU, GPU, NPU, memory, and answer speed](./_assets/assistant-ui.jpg)

## Deployment and Usage

Follow these steps to deploy and use the application:

1. [Install the Application](./install-doc-assistant.md) — Prepare the device, download the approved
   models, and start the application.
2. [Access Application User Interface](./access-application.md) — Open the touch UI locally, in
   kiosk mode, or through an SSH tunnel.
3. [Operator Guide](./operator-guide.md) — Ask questions, open cited pages, manage the library,
   and choose models and devices.
4. [Application Operations](./application-operations.md) — Lifecycle commands, readiness check,
   model changes, troubleshooting, and tests.

## Features

- **Grounded answers** — numbered steps, each citing the manual page that supports it. When the
  manuals do not contain the answer, the assistant says "Not found in the loaded manuals" and
  lists the closest pages.
- **Page viewer** — a citation opens the original PDF at the cited page in a read-only pdf.js
  viewer, so the diagrams are shown next to the answer.
- **Library** — multi-file upload with per-file progress, enforced limits, and clear rejection
  reasons. The search index is kept on disk.
- **Per-stage model and device choice** — for the LLM, the embedding, and the reranker, choose
  the model and the device (CPU, GPU, or NPU). A failed change restores the previous
  configuration.
- **Device metrics** — live CPU, GPU, NPU, memory, and power, plus the time to first token and
  tokens per second of the last answer.
- **Benchmark, Prerequisites, Architecture, and Demo pages** — the Demo page uses public-domain
  Federal Aviation Administration (FAA) maintenance handbooks.
- **Privacy** — no outbound connections at runtime, no chat history, and no question or
  document text in logs or metrics. An optional ephemeral mode keeps the library in RAM.
- **Languages** — English and Polish UI and answers.

## Architecture

![Handheld User Documentation Assistant architecture](./_assets/architecture.svg)

The Backend calls only the stock APIs of the Open Edge Platform services. Chat Q&A Core
ingests the documents, keeps the FAISS index, reranks the retrieved passages, and streams the
answer with its sources. The Backend maps the sources to page citations and applies the
grounding rule. Metrics Manager samples the platform once per second and stores the answer
speed that the Backend pushes. The running application also shows a live view of the stack on
its **Architecture** page. See [Architecture](./architecture.md) for the pipelines, data stores,
and telemetry.

## Components

| Service | Image | Role |
| ------- | ----- | ---- |
| Chat Q&A Core | `intel/chatqna:core_2026.3.0` base with a pinned `app/` source, built as `doc-assistant/chatqna` | Ingestion, embedding, FAISS index, reranking, and LLM generation |
| Metrics Manager | `intel/metrics-manager:2026.3.0` | Hardware telemetry and application KPIs |
| Backend | `doc-assistant/backend` (built locally) | Application logic; calls stock microservice APIs only |
| NGINX and UI | `doc-assistant/ui` (built locally) | The only published port; serves the UI and proxies `/api` |
| Socket proxy | `nginxinc/nginx-unprivileged:1.30.6-alpine` | Allows only inspect and restart of the Chat Q&A Core container |

All images are pinned by digest in
[`config/images.env`](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/soldier/applications/documentation-assistant/config/images.env). Model sources and licenses are listed in
[Models](./models.md) and [third-party-programs.md](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/soldier/applications/documentation-assistant/third-party-programs.md).

## Reference

- [Architecture](./architecture.md) — Components, question and ingestion pipelines, data stores,
  telemetry, and security.
- [Models](./models.md) — Approved models, provenance rules, device placements, and NPU
  constraints.
- [Benchmarks and Evaluation](./benchmarks.md) — Benchmark page, `make benchmark`, metrics,
  targets, and the ground-truth format.
- [Limits and Known Limitations](./limits.md) — Upload limits and known limitations.
- [Privacy and Data Handling](./privacy.md) — What is stored where, ephemeral mode, and network
  use.
- [Release Notes](./release-notes.md) — Changes in each release.

## Further Reading

- [Chat Q&A Core documentation](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/chat-question-and-answer-core/index.html)
- [Metrics Manager documentation](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/metrics-manager/index.html)

<!--hide_directive
:::{toctree}
:hidden:

Install the Documentation Assistant <./install-doc-assistant.md>
Access Application User Interface <./access-application.md>
Operator Guide <./operator-guide.md>
Application Operations <./application-operations.md>
Architecture <./architecture.md>
Models <./models.md>
Benchmarks and Evaluation <./benchmarks.md>
Limits and Known Limitations <./limits.md>
Privacy and Data Handling <./privacy.md>
Release Notes <./release-notes.md>

:::
hide_directive-->
