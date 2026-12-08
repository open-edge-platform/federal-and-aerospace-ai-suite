# Handheld User Documentation Assistant

An offline assistant for maintenance manuals on Intel® Core™ Ultra handheld devices. A field
technician uploads repair manuals (PDF, DOCX or TXT) and asks questions in plain language. The
answers are numbered procedure steps with page citations, and a citation opens the manual at the
cited page with its diagrams. You choose the model and the device (CPU, GPU or NPU) for each AI
stage: LLM, embedding and reranker.

The application is built on Open Edge Platform components: **chatqna-core** for
retrieval-augmented generation and **metrics-manager** for platform telemetry. A FastAPI backend
and a touch web UI run on top of them. Models are downloaded once by `make prereq`. After that,
all inference runs on the device, the application works offline, and no data leaves the device.

## Features

- **Grounded answers.** Numbered steps, each citing the manual page that supports it. If the
  manuals do not contain the answer, the assistant says "Not found in the loaded manuals" and
  lists the closest pages.
- **Page viewer.** A citation opens the original PDF at the cited page (read-only pdf.js).
- **Library.** Multi-file upload with per-file progress, enforced limits and clear rejection
  reasons. The search index is kept on disk.
- **Settings.** Model and device for each stage. Applying a change restarts the answer service,
  and the previous configuration is restored if the change fails.
- **Metrics panel.** Live CPU, GPU, NPU, memory and power, plus the time to first token and the
  tokens/s of the last answer.
- **Benchmark, Prerequisites, Architecture and Demo pages.** The Demo page uses the
  public-domain FAA maintenance handbooks.
- **Privacy.** No outbound connections at runtime. There is no chat history, and no question or
  document text in logs or metrics. An optional ephemeral mode keeps the library in RAM.
- English and Polish UI and answers.

## Project Structure

```text
Makefile      Lifecycle targets (run `make` for the list)
AGENTS.md     Contract for contributors and AI agents
backend/      FastAPI backend: library and limits, ask pipeline with citations, settings and
              switching, metrics relay, prerequisites, architecture, demo, benchmarks; tests/
ui/           Vite + TypeScript + Lit touch UI with pdf.js; i18n en, pl; vitest and Playwright tests
compose/      compose.yaml (profiles core, bench), GPU, NPU and ephemeral overlays
config/       Pinned images, model allowlist, default settings, placement matrix, chatqna prompts,
              nginx, socket proxy, Telegraf, demo manifest, benchmark corpus
docker/       Derived chatqna-core image (NPU driver, OpenVINO 2026.4.1) and model-export image
scripts/      Make target implementations, host checks, provenance check, offline capture
eval/         Ground-truth question sets (questions and page numbers only)
tools/        Benchmark driver and report, eval validator, metrics extraction and charts,
              hardware report
docs/         User guide
```

## Stack

| Service | Image | Role |
|---|---|---|
| chatqna-core | `intel/chatqna:core_2026.3.0-rc2` base + pinned `app/` source, built as `doc-assistant/chatqna` | Ingestion, embedding, FAISS index, reranking and LLM generation |
| metrics-manager | `intel/metrics-manager:2026.1.0` | Hardware telemetry and app KPIs |
| Backend | `doc-assistant/backend` (built from `backend/`) | Application logic; calls the service APIs only |
| nginx + UI | `doc-assistant/ui` (built from `ui/`) | The only published port; serves the UI and proxies `/api` |
| socket-proxy | `nginxinc/nginx-unprivileged:1.30.6-alpine` | Allows only inspect and restart of the chatqna container |

All images are pinned by digest in `config/images.env`. See
[Architecture](docs/user-guide/architecture.md).

## Prerequisites

| Item | Requirement |
|---|---|
| OS | Ubuntu 24.04 or later (`make prereq` installs the host packages on Ubuntu) |
| Hardware | Intel® Core™ Ultra with 16 GB RAM or more. The Intel GPU (`xe`/`i915`) and NPU (`intel_vpu`) are optional, and are used by default when present |
| Disk | 35 GB free |
| Tools | `make`; `make prereq` installs Docker Engine with the Compose plugin, `python3` and `curl` when missing |
| Network | Needed once, for `make prereq` and the optional `make demo-prereq` |

## Quick Start

```bash
make prereq        # online once: host setup, .env, images, approved models, provenance check
make demo-prereq   # optional: FAA handbooks for the Demo page
make check         # prerequisites report (no network)
make run           # prints the URL, by default http://127.0.0.1:8090
```

See [Install and uninstall](docs/user-guide/install.md) for details, proxies and optional models.

## Endpoints

The application binds to `127.0.0.1` and has no login. See the secure configuration section in
[install.md](docs/user-guide/install.md) before you change `BIND_ADDRESS`.

| Endpoint | URL |
|---|---|
| UI | http://127.0.0.1:8090 |
| API | http://127.0.0.1:8090/api/v1 |
| OpenAPI schema | http://127.0.0.1:8090/api/openapi.json |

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

## Development

```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && cd ..
cd ui && npm ci && cd ..
make test
```

See [AGENTS.md](AGENTS.md) for the architecture boundaries, pins and rules that every change
must keep.

## Documentation

- [User Guide](docs/user-guide/index.md)
- [Install and uninstall](docs/user-guide/install.md)
- [Using the assistant](docs/user-guide/usage.md)
- [Architecture](docs/user-guide/architecture.md)
- [Models](docs/user-guide/models.md)
- [Benchmarks and evaluation](docs/user-guide/benchmarks.md)
- [Limits and known limitations](docs/user-guide/limits.md)
- [Privacy and data handling](docs/user-guide/privacy.md)
- [Troubleshooting](docs/user-guide/troubleshooting.md)
- [Release notes](docs/user-guide/release-notes.md)

The demo handbooks are U.S. Government works (public domain). They are downloaded by
`make demo-prereq` and are not part of this repository.

## Contribute

Read [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on submitting issues and pull requests.
To report a security vulnerability, follow [SECURITY.md](SECURITY.md).

## License

The Handheld User Documentation Assistant is licensed under the [Apache 2.0](LICENSE) license.
Models are downloaded from their publishers under their own licenses (see
[Models](docs/user-guide/models.md)).

## Intended Use

This application is intended for reference and demonstration purposes, not for production
environments. It has no user accounts or authentication and is designed for a single user on an
offline device. Access control and TLS termination for any wider exposure are assumed to be
provided at the infrastructure level.
