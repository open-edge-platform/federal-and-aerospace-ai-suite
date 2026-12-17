<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Review the new features and known issues of the Handheld User Documentation Assistant.
   :keywords: release notes, new features, known issues, limitations
```
hide_directive-->

# Release Notes: Handheld User Documentation Assistant

## Version 2027.0.0

**Release Date**: To be announced

First release. The Handheld User Documentation Assistant is an offline assistant for
maintenance manuals on Intel® Core™ Ultra handheld devices. It is built on the Open Edge
Platform Chat Q&A Core and Metrics Manager microservices, orchestrated by Docker Compose and a
Make lifecycle.

**New**:

- Ask page with numbered procedure steps, page citations, and a grounding rule: answers that
  the loaded manuals do not support are refused, and the closest pages are listed instead.
- Read-only page viewer (pdf.js) that opens a citation at the cited page.
- Library with multi-file upload of PDF, DOCX, and TXT files, enforced limits, and coded
  rejection reasons. The search index is kept on disk; an optional ephemeral mode keeps the
  library in RAM.
- Model and device (CPU, GPU, or NPU) per stage (LLM, embedding, and reranker) on the Settings
  page, with automatic rollback when a change fails. Default LLM: Gemma 4 E2B (INT4).
- Live device metrics (CPU, GPU, NPU, memory, and power) and answer speed from
  Metrics Manager.
- Benchmark page with model and device sweeps and CSV or HTML reports, plus `make benchmark`
  for scripted load and evaluation runs.
- Prerequisites, Architecture, and Demo pages. The Demo page uses public-domain
  Federal Aviation Administration (FAA) maintenance handbooks downloaded by
  `make demo-prereq`.
- English and Polish UI and answers.
- One-time online setup (`make prereq`) with an approved model allowlist and a provenance
  check; no outbound connections at runtime.

**Known issues and limitations**:

- Text only: figures and diagrams are not extracted. Citations are page-level.
- Questions wait while a document is being indexed.
- The LLM on the NPU caps the prompt at 4,096 tokens and gives shorter answers than on the GPU.
- Every model and device placement has the status `expected` until it is validated on a
  target device.
- The application has no login and is supported only on a single-user device bound to
  `127.0.0.1`.

See [Limits and Known Limitations](./limits.md) for the full list.
