<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Handheld User Documentation Assistant: app contract

A thin app layer (backend and touch UI) on top of stock Open Edge Platform components. Read
[docs/user-guide/architecture.md](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/architecture.md) before you change the
architecture.

## Boundaries

```text
Browser -> nginx (HTTP, only published port) -> UI static files, /api -> backend
backend -> chatqna-core  /{chat,documents,health,devices,model}
backend -> metrics-manager  GET /api/v1/metrics/latest, POST /api/v1/metrics (app KPIs)
backend -> socket-proxy -> Docker API: inspect + restart doc-assistant-chatqna only
chatqna-core, metrics-manager, socket-proxy: internal networks, no internet
```

- **Stock first.** chatqna-core runs as the pinned stock base image, with `app/` from one pinned
  `edge-ai-libraries` commit (`CHATQNA_SOURCE`). That source adds:
  - the returned sources (`RETURN_SOURCES`);
  - the GPU/NPU extension (the LLM on the NPU through OpenVINO GenAI with an INT4 channel-wise
    export, and the embedding and reranker on the NPU at static shapes);
  - configurable embedding pooling, prefixes and precision;
  - the persistent FAISS index (`INDEX_DIR`).

  CPU and GPU keep the stock optimum-intel path. Do not add other changes, do not replace its
  model download/convert/load path, and do not add a custom model server. Fix a missing
  interface in chatqna-core itself, not with a workaround in the app.
- **One exception to the stock export path.** LLMs with an `export:` block in
  `config/models.yaml` are exported by `scripts/export_model.py` (NNCF INT4) into the stock cache
  layout. chatqna-core still loads them itself.
- **One metrics collector.** metrics-manager with `config/metrics/telegraf.conf` is the only
  collector. The backend pushes app KPIs to it and never samples the platform itself.
- **The socket proxy allowlist** (`config/socket-proxy/nginx.conf`) stays at inspect and restart
  of the chatqna container. Any change needs a test that other paths still return 403.
- **No text in logs or metrics.** Logs and metrics carry IDs, counts and timings only, never
  question, answer or document text. There is no chat history.
- **Offline at runtime.** `make check`, `run` and `stop` make no outbound calls. Only
  `make prereq`, `make demo-prereq` and `make bench-venv` use the network. Runtime containers set
  `HF_HUB_OFFLINE=1`.
- The UI talks only to `/api/v1`, never to chatqna or metrics-manager directly.

## Models

- Use only the models in `config/models.yaml`, at their pinned revisions. Each one must be in
  the approved register in [docs/user-guide/models.md](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/models.md).
- Never persist Hugging Face tokens in `.env`, configs, logs or Git.

## Devices

- Every model (LLM, embedding, reranker) can run on the CPU, GPU or NPU.
  `config/xpu-matrix.yaml` lists the placements; GPU and NPU are `expected` for all catalog
  models. A cell becomes `validated` only after the functional check passes and load time, TTFT,
  decode rate and end-to-end latency are recorded on the target device.
- Defaults use the accelerators: the LLM on the GPU, the embedding and reranker on the NPU
  (`config/settings.default.yaml`). `make prereq` probes the devices the chatqna image sees
  (`scripts/probe_devices.py`) and writes these values to `.env`:
  - `DEFAULT_LLM_DEVICE`: GPU, else CPU;
  - `DEFAULT_EMBEDDING_DEVICE` and `DEFAULT_RERANKER_DEVICE`: NPU, else GPU, else CPU.

  Values already in `.env` are kept.
- NPU jobs run one at a time in chatqna-core. Keep the static shapes: embedding [4, 512] and
  reranker [2, 512]. Smaller embedding batches and concurrent NPU jobs cause NPU MMU faults on
  Panther Lake. The exception is embeddinggemma-2, which runs at [1, 512] (`npu_batch: 1` in
  `config/models.yaml`) because the NPU compiler miscompiles it at batch > 1.

## Pins

- Images are pinned by digest in `config/images.env`. No floating tags.
- chatqna-core source: `CHATQNA_SOURCE` pins an `edge-ai-libraries` commit. Its
  `pyproject.toml` and `uv.lock` must match the `CHATQNA_BASE_IMAGE` release (2026.3.0). A new
  base digest or commit means bumping `CHATQNA_IMAGE` and re-running the chatqna-core tests.
- `docker/chatqna.Dockerfile` only replaces `app/` and adds the model seeding scripts. The stock
  2026.3.0 image already ships the NPU user-space driver (linux-npu-driver v1.39.1 and the
  level-zero loader), OpenVINO 2026.5.0 with GenAI and tokenizers, and the Gemma 4
  dependencies (nncf, optimum-intel, transformers, torchvision). Do not add packages there.

## Commands

```bash
make prereq && make check && make run   # install (online once), check, start
make test                               # pytest (backend) + vitest (ui) + eval schema check
make benchmark                          # idle + ask scenarios -> reports/<ts>/report.md
scripts/offline-capture.sh 120          # outbound connections from app containers (expect 0)
```

Backend dev: `cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
&& .venv/bin/pytest -q`. UI dev: `cd ui && npm ci && npm run format:check && npm test && npm run build` (`npm run format` applies Prettier).

## Evidence

- Report every performance number together with the hardware, models, devices and precision it
  was measured with. Use the Benchmark page or `make benchmark`, which record all of them.
- `eval/*.jsonl` hold questions, gold pages and IDs, never manual text. `tools/validate_eval.py`
  checks the schema (see [docs/user-guide/benchmarks.md](../../../handheld-multi-modal/docs/user-guide/documentation-assistant/benchmarks.md)).
- `data/`, `reports/` and `.env` are local only and are never committed.
