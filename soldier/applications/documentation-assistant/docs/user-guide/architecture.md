<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Review the architecture of the Handheld User Documentation Assistant, including components, networks, question pipeline, ingestion, model placement, data stores, telemetry, and security design.
   :keywords: architecture, Chat Q&A Core, Metrics Manager, retrieval-augmented generation, RAG, NGINX, FAISS, Docker Compose, socket proxy, telemetry, security
```
hide_directive-->

# Architecture

The Handheld User Documentation Assistant is a Docker Compose application. A thin application
layer (Backend and touch UI) runs on top of Open Edge Platform (OEP): the **Chat Q&A Core**
(`chatqna-core`) sample application handles retrieval-augmented generation (RAG) and the
**Metrics Manager** (`metrics-manager`) microservice collects platform telemetry.
Every model runs on the device, on the CPU, GPU, or NPU, and the application makes no
outbound network calls at runtime.

## Design Principles

| Principle | Consequence |
| --- | --- |
| Disconnected at runtime | Only `make prereq` and `make demo-prereq` use the network. `make check`, `run`, `stop`, and normal sessions make no outbound connections. Images and models are pinned. |
| Built on stock components | Chat Q&A Core runs as a pinned base image with a pinned `app/` source. Metrics Manager is used unchanged. The application adds only business logic. |
| Approved models only | Every model passes the provenance review in [Models](./models.md). `make prereq` and `make check` enforce the allowlist. |
| Touch-first, single user | A landscape web UI is shown full screen. It has large touch targets and no hover-only actions. |
| Privacy by default | Questions, answers, and document text never reach logs or metrics. There is no chat history. An ephemeral mode keeps the library in RAM. |

## Components

![Handheld User Documentation Assistant architecture](./_assets/architecture.svg)

| Component | Image | Role |
| --- | --- | --- |
| NGINX + UI | built locally (`UI_IMAGE`) | The only published port. Serves the touch UI: Ask, Library, Settings, Benchmark, Prerequisites, Architecture, and Demo pages, plus the bundled pdf.js viewer. Proxies `/api` to the Backend, with Server-Sent Events (SSE) unbuffered. |
| Backend | built locally (`BACKEND_IMAGE`), FastAPI | Upload validation and limits, document library and re-ingestion, answer assembly with page citations, grounding rule, settings and pipeline switching, metrics relay, prerequisite checks, architecture view, demo and benchmark runs. |
| Chat Q&A Core | `intel/chatqna:core_2026.3.0` base, plus `app/` from `CHATQNA_SOURCE` (`docker/chatqna.Dockerfile`) | Runs in one process: PDF/DOCX/TXT ingestion, chunking, embedding, the FAISS index, reranking, and LLM generation. Returns the retrieved sources with each answer. |
| Metrics Manager | `intel/metrics-manager:2026.3.0` | The only metrics collector. Telegraf runs the Metrics Manager CPU, GPU, and NPU plugins and samples the CPU, GPU, NPU, memory, and power every second. It also stores the application KPIs that the Backend pushes, and writes a JSONL file for `make benchmark`. |
| Socket proxy | `nginx-unprivileged` | Allows the Backend exactly two Docker API calls: inspect and restart of the Chat Q&A Core container. Every other call gets 403. |

The pinned image digests are in `config/images.env`.

### Networks

| Network | Members | Outbound route |
| --- | --- | --- |
| `front` | `nginx`, `backend` | Yes; nothing on it opens outbound connections |
| `back` | `backend`, `chatqna`, `metrics-manager` | No (internal) |
| `control` | `backend`, `socket-proxy` | No (internal) |

Only NGINX publishes a port: `127.0.0.1:8090` by default, set with `BIND_ADDRESS` and `HTTP_PORT` in `.env`.

## Question Pipeline

```mermaid
sequenceDiagram
  participant UI
  participant BE as Backend
  participant CQ as Chat Q&A Core
  participant MM as Metrics Manager
  UI->>BE: POST /api/v1/ask (SSE)
  BE->>CQ: /chat (stream, return sources)
  CQ->>CQ: embed question, FAISS top 20 (MMR), rerank, keep top 3
  CQ-->>BE: answer tokens, then sources [S1..Sn] with page and score
  BE->>BE: map [Sx] to page citations, apply grounding rule
  BE-->>UI: tokens, then the structured answer
  BE->>MM: TTFT, tokens/s, token counts (tags: stage, model, device)
```

1. The Backend forwards the question to Chat Q&A Core. Chat Q&A Core retrieves 20 candidate
   chunks and keeps the 3 best after reranking. Each chunk goes into the prompt with a label:
   `[S1] <file>, page <n>`.
2. The LLM writes numbered steps and ends each one with the label of the source that supports
   it.
3. The Backend maps each label to the document and page and drops unknown labels. It never
   invents a citation.
4. **Grounding rule:** if the best reranker score is below `MIN_RELEVANCE`, or the model
   answers `NOT_FOUND`, the answer is "Not found in the loaded manuals" and the closest pages
   are listed instead.
5. The Backend measures the time to first token, tokens per second, and token counts on the
   stream. It pushes them to Metrics Manager.

### Answer Schema

`POST /api/v1/ask` streams `token` events and then one `answer` event:

```json
{
  "answer_id": "…", "language": "en", "grounded": true,
  "steps": [{"n": 1, "text": "…", "warning": false, "citations": ["S2"]}],
  "citations": [{"id": "S2", "doc_name": "manual.pdf", "page": 141, "page_label": "4-17", "snippet": "…"}],
  "metrics": {"ttft_ms": 0, "tpot_ms": 0, "tokens_per_s": 0, "e2e_ms": 0,
              "devices": {"llm": "GPU", "embedding": "NPU", "reranker": "NPU"}}
}
```

The Backend publishes its OpenAPI schema at `/api/openapi.json`.

## Ingestion

1. The Backend checks the upload: file type by content, size, page count, and the library limits
   (see [Limits and Known Limitations](./limits.md)). Rejected files get a coded reason.
2. The Backend stores the original in `data/app/originals/` and records it in SQLite.
3. Documents are sent to Chat Q&A Core one at a time, because Chat Q&A Core embeds synchronously.
   Questions wait while a document is indexed, and the UI shows an estimate.
4. Chat Q&A Core saves its FAISS index to `data/chatqna/index` after every change. A restart
   keeps the index. The Backend re-ingests the stored originals only when Chat Q&A Core no
   longer lists them, for example after a change of embedding model or embedding settings, in
   ephemeral mode, or after a crash during a save.

## Model Placement and Switching

Each stage (LLM, embedding, reranker) has a model and a device, chosen on the Settings page.
`config/xpu-matrix.yaml` lists the placements offered for each model (see [Models](./models.md)).

When you apply a change, the Backend:

1. validates it;
2. writes the Chat Q&A Core configuration;
3. restarts the Chat Q&A Core container through the socket proxy;
4. waits until the models are loaded;
5. re-ingests any documents missing from the index.

If any step fails, the previous configuration is restored. The time to ready is kept in the
Settings history.

| Device | Path in Chat Q&A Core |
| --- | --- |
| CPU, GPU | optimum-intel (OpenVINO™). LLMs are INT8, or INT4 for models with an `export:` block in `config/models.yaml` (Gemma 4 E2B). |
| NPU | Static shapes. The LLM runs through OpenVINO™ GenAI from an INT4 channel-wise export (`<model>/npu`, created by `make prereq` when an NPU is present), with the prompt capped at 4,096 tokens. The embedding runs at [4, 512] ([1, 512] for embeddinggemma-2) and the reranker at [2, 512]. NPU jobs run one at a time. |

By default the LLM runs on the GPU and the embedding and reranker on the NPU. `make prereq`
falls back to the GPU or CPU when a device is not present.

## Data Stores

| Store | Holds | Persistence |
| --- | --- | --- |
| FAISS (`data/chatqna/index`) | Chunk vectors, chunk text, source and page metadata | Disk, saved on every change; memory only in ephemeral mode |
| Originals (`data/app/originals`) | Uploaded PDF, DOCX, and TXT files (sha256 checked) | Disk; tmpfs in ephemeral mode |
| SQLite (`data/app/app.sqlite3`) | Settings, document list and status, switch history. No chat history | Disk; tmpfs in ephemeral mode |
| Model cache (`data/chatqna/model_cache`) | Approved Hugging Face snapshots and OpenVINO™ Intermediate Representation (IR), `models.lock.json` | Disk, written by `make prereq` |
| Metrics (`data/metrics/metrics.jsonl`) | Platform series and application KPIs (numbers and IDs only) | Disk, rotated at 50 MB |

## Telemetry

Metrics Manager runs Telegraf with `config/metrics/telegraf.conf`. The image loads only one
configuration file — the application ships a complete one. The configuration:

- samples every second;
- runs the Metrics Manager `mm-plugin-cpu`, `mm-plugin-gpu` and `mm-plugin-npu` collectors;
- includes `intel_powerstat` for package and DRAM power;
- writes a rotated JSONL file on the metrics volume;
- has no external push.

The Backend polls `/api/v1/metrics/latest` once per second, maps the series to the fields of the
metrics panel, and sends them to the UI over SSE. Fields the platform does not report show "n/a"
with the reason.

| Panel field | Source series |
| --- | --- |
| CPU user, system, overall % | `cpu_usage_user`, `cpu_usage_system`, 100 − `cpu_usage_idle` |
| CPU frequency, temperature | `cpu_frequency_avg_frequency_hz`, `temp_temp` |
| Package power | `powerstat_package_current_power_consumption_watts` (falls back to `gpu_power_power_w{type=pkg_cur_power}`) |
| GPU engines, frequency, power | `gpu_engine_usage_usage{engine}`, `gpu_frequency_cur_freq_hz`, `gpu_power_power_w{type=gpu_cur_power}` |
| NPU utilization, frequency, memory, temperature, power, bandwidth | `npu_utilization`, `npu_frequency_hz`, `npu_memory_bytes`, `npu_temperature_c`, `npu_power_w`, `npu_bandwidth_bytes_per_second` |
| Memory used and available | `mem_used`, `mem_total`, `mem_available_percent` |
| Answer speed | Application KPIs `docassist_ttft_ms`, `docassist_tpot_ms`, `docassist_tokens_per_s`, token counts |

## Security

- The application has no user accounts or authentication and is designed for a single-user,
  offline device. Exposing it on another interface (`BIND_ADDRESS`) without an additional access
  control in front of it is outside the supported configuration.
- Only NGINX publishes a port, bound to `127.0.0.1` by default. All other services are on
  internal networks.
- The API accepts only IP addresses, `localhost`, and the host names in `ALLOWED_HOSTS`, which
  blocks DNS rebinding.
- NGINX sends a strict Content-Security-Policy (no inline or remote scripts), plus HTTP
  Strict Transport Security (HSTS), `X-Frame-Options: DENY`, and no referrer.
- The PDF viewer uses the pdf.js core only: no scripting, no XFA forms, read-only.
- Containers run as the host user with all capabilities dropped and `no-new-privileges`. The
  NGINX, Backend, and socket proxy root file systems are read-only.
- The socket proxy mounts the host Docker socket read-write, which it needs to restart the
  Chat Q&A Core container. Access to the Docker API is equivalent to root on the host. The
  proxy passes only the inspect and restart calls for that one container and returns 403 for
  everything else. Only the Backend can reach it, on the internal `control` network; NGINX
  cannot. A compromised Backend could still restart Chat Q&A Core, but it cannot make any other
  Docker API call.
- Metrics Manager needs privileged access to read the platform counters. It has no published
  port.
- `.env` has mode 600. `data/app` and `data/chatqna/index` have mode 700. No Hugging Face token
  is stored.

See [Privacy and Data Handling](./privacy.md) for data handling and
[SECURITY.md](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/SECURITY.md) for vulnerability reporting.
