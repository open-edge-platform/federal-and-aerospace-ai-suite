# Release notes

## 0.1.0

First release of the Handheld User Documentation Assistant.

### Features

- Ask questions about uploaded PDF, DOCX and TXT manuals and get numbered steps with page
  citations. A citation opens the manual at the cited page in the bundled pdf.js viewer.
- Grounding rule: answers below the `MIN_RELEVANCE` threshold are refused with "Not found in the
  loaded manuals", and the closest pages are listed.
- Model and device choice for each stage (LLM, embedding, reranker) on the CPU, GPU or NPU. If
  applying a change fails, the previous configuration is restored automatically.
- Default models:
  - LLM: `google/gemma-4-E2B-it` (INT4), on the GPU;
  - embedding: `google/embeddinggemma-2`, on the NPU;
  - reranker: `cross-encoder/ms-marco-electra-base`, on the NPU.

  `make prereq` falls back to the GPU or CPU when a device is missing.
- The search index is kept on disk, so a restart does not re-index the library.
- Live metrics panel: CPU, GPU, NPU, memory, power and the speed of the last answer, from
  metrics-manager.
- Benchmark page with model × device sweeps and CSV, HTML and PDF reports. `make benchmark` adds
  platform metrics and an answer-quality evaluation.
- Prerequisites, Architecture and Demo pages. The Demo page uses the public-domain FAA
  maintenance handbooks.
- Offline at runtime. Ephemeral mode, a strict Content-Security-Policy, a Docker socket proxy
  that allows only two API calls, and no question or document text in logs or metrics.

### Components

| Component | Version |
|---|---|
| chatqna-core base image | `intel/chatqna:core_2026.3.0-rc2` |
| metrics-manager | `intel/metrics-manager:2026.1.0` |
| OpenVINO, OpenVINO GenAI, openvino-tokenizers (chatqna image) | 2026.4.1 |
| NPU user-space driver (chatqna image) | linux-npu-driver v1.38.0 |
| nginx | `nginx-unprivileged:1.30.6-alpine` |

### Known issues

See [limits.md](limits.md). In particular:

- There is no OCR, so scanned PDFs without a text layer are rejected.
- Answers are text only; figures are visible through the cited page.
- Model and device placements have the status `expected`. None is `validated` yet (see
  [models.md](models.md)).
