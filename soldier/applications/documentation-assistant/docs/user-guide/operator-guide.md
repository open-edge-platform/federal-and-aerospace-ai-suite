<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Use the Handheld User Documentation Assistant to ask questions, open cited pages, manage the library, choose models and devices, and run benchmarks.
   :keywords: operator guide, ask, page viewer, library, settings, benchmark, device metrics, citations
```
hide_directive-->

# Operator Guide

This guide describes how to use the Handheld User Documentation Assistant. To open the UI,
follow the steps in [Access Application User Interface](./access-application.md).

The UI is built for a landscape touch screen. The navigation rail on the left opens the pages.
The header shows the state of the answer service and the devices of the current pipeline.
**EN/PL** in the header switches the UI and answer language, and **Metrics** opens the device
metrics panel.

![Ask page with an answer and the device metrics panel](./_assets/assistant-ui.jpg)

## Contents

- [Ask](#ask)
  - [How the Assistant Answers](#how-the-assistant-answers)
  - [Page Viewer](#page-viewer)
  - [Device Metrics](#device-metrics)
- [Library](#library)
- [Settings](#settings)
  - [Pipeline](#pipeline)
  - [Applying Changes](#applying-changes)
- [Benchmark](#benchmark)
- [Prerequisites](#prerequisites)
- [Architecture](#architecture)
- [Demo](#demo)

## Ask

![Ask page](./_assets/guide-ask.jpg)

1. Type a question, for example "How do I tie down a small aircraft outdoors?", and tap
   **Ask**. Enter also asks; Shift+Enter starts a new line.
2. The answer streams in and is then shown as numbered **Procedure** steps. Warnings and
   cautions from the manual are highlighted.
3. Every step has one or more citation chips, for example `S1 · manual p. 29 (1-8)`. The first
   number is the PDF page; the value in brackets is the page label printed in the manual.
4. Tap a chip to open the manual at that page in the [Page Viewer](#page-viewer).

Under the answer, a line shows the time to first token, the tokens per second, the token count,
the total time, and the device of the LLM.

If the library is empty, the page links to the **Library**. Questions wait while a document is
indexed, and the page shows an estimate.

### How the Assistant Answers

Chat Q&A Core retrieves 20 candidate passages from the manuals and keeps the 3 best after
reranking. The LLM writes numbered steps and cites a passage for each step. The Backend maps
each citation to the document and page and drops unknown citations; it never invents one.

If the best passage is less relevant than **Minimum relevance** in Settings, or the model finds
no answer in the passages, the assistant says **"Not found in the loaded manuals"** and lists
the **Closest pages** instead of guessing. Questions in Polish are translated into English for
the search, because the manuals are searched in English.

### Page Viewer

![Page viewer](./_assets/guide-viewer.jpg)

The viewer shows the original PDF page, read-only, with its diagrams. Use **Previous page**,
**Next page**, **Zoom in**, and **Zoom out**. The passage that the answer used is shown below the
page. Sources that are not PDFs (DOCX, TXT) show the passage only.

### Device Metrics

The **Metrics** panel shows live values from Metrics Manager, updated once per second:

- **CPU** — overall, user, and system use, frequency, temperature, and package power;
- **GPU** — compute and copy engine use, frequency, and power;
- **NPU** — utilization, frequency, memory, temperature, and power;
- **Memory** — used and available;
- **Last answer** — time to first token, tokens per second, and tokens.

The device that runs the current stage is highlighted. Values that the device does not report
show **n/a** with the reason, for example "not reported on this device".

## Library

![Library page](./_assets/guide-library.jpg)

- **Add documents**, or drop PDF, DOCX, or TXT files on the page. Each file shows its own
  progress: Queued, Checking, Indexing (with an estimate), and Ready, or the reason it was **Not
  added**.
- The limits are shown above the list (see [Limits and Known Limitations](./limits.md)).
- **View** opens a PDF. **Delete** removes a document from the index and the device. **Delete
  all documents** purges the library.
- Indexing a large manual takes minutes, faster with the embedding on the NPU. Questions wait
  until it is finished, because Chat Q&A Core embeds and answers in the same process.

## Settings

![Settings page](./_assets/guide-settings.jpg)

### Pipeline

For each stage, **Answer model (LLM)**, **Embedding**, and **Reranker**, pick the model and the
device (CPU, GPU, or NPU). By default the LLM runs on the GPU and the embedding and reranker run
on the NPU; `make prereq` falls back to the GPU or CPU when a device is not present.

Each model shows a card with its parameters, use, backend, supported devices, and license. A
note under a device button shows:

- **not present on this device** — the device is missing;
- **not installed** — the model files for that device are missing, for example the NPU export
  of an LLM. The hint names the `make prereq` command that installs them;
- the placement status — **validated**, **expected to work**, **not yet verified**, or **not
  supported**.

Devices that cannot be used are disabled. With the LLM on the NPU, the prompt is capped and
questions wait for each other (see [Limits and Known Limitations](./limits.md)).

The page also sets the answer and interface language, the maximum answer length, **Minimum
relevance for an answer**, and the **Upload limits**.

### Applying Changes

Tap **Apply**. Changes to models, devices, language, or maximum answer length restart Chat Q&A
Core, and a change of embedding model also re-indexes every document. The header shows the
progress: checking the new settings, writing the configuration, restarting, loading the models,
re-indexing, and ready. The time to ready is kept in the history. If the new configuration
fails, the previous one is restored. **Discard changes** drops edits that are not applied.

## Benchmark

![Benchmark page](./_assets/guide-benchmark.jpg)

The Benchmark page compares models and devices on this device. Pick the models and devices to
sweep for each stage and a preset (**Quick** or **Standard**), then start the run. Each job
restarts Chat Q&A Core with one placement, indexes a fixed 12-page corpus, and asks fixed
questions. Settings are locked while the run is in progress, and your settings and library are
restored at the end.

The results show the load time, indexing rate, time to first token, decode rate, latency,
utilization, power, and memory, and can be downloaded as CSV or HTML. See
[Benchmarks and Evaluation](./benchmarks.md).

## Prerequisites

![Prerequisites page](./_assets/guide-prerequisites.jpg)

The Prerequisites page shows the same checks as `make check`: device, drivers, Docker, images,
models, and their revisions. It adds live checks: Chat Q&A Core, the devices that Chat Q&A Core
sees, the restart path through the socket proxy, and the telemetry series. Each problem has a
fix hint. **Re-run checks** refreshes the live part; run `make check` on the device to refresh
the host part.

## Architecture

![Architecture page](./_assets/guide-architecture.jpg)

The Architecture page is a view of the running stack, generated from the Compose file and the
current settings. It shows the diagram; the components (application logic, Open Edge Platform
services, and supporting services); the APIs and whether they are standard; the models with
their devices; and the data stores.

## Demo

![Demo page](./_assets/guide-demo.jpg)

The Demo page is shown after `make demo-prereq`. **Load C-S** loads one Federal Aviation
Administration (FAA) handbook (677 pages, a few minutes on the CPU); **Load C-M** loads three
(about 2,200 pages). The scripted questions open the Ask page with the question filled in. The
handbooks are U.S. Government works (public domain).
