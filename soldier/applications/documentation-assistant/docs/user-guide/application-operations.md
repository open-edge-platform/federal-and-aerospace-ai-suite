<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Run and maintain the Handheld User Documentation Assistant, including lifecycle commands, offline starts, the readiness check, model and device changes, troubleshooting, and tests.
   :keywords: operations, make prereq, make run, make check, troubleshooting, models, devices, tests
```
hide_directive-->

# Application Operations

Run the commands from the `documentation-assistant` directory. The Makefile owns setup and the
application lifecycle. Run `make` on its own for the command list.

## Lifecycle Commands

```bash
make prereq          # (network, sudo once) host setup, .env, images, approved models, launcher
make demo-prereq     # (network) download and verify the FAA demo handbooks, enable the Demo page
make check           # prerequisites report and provenance check; no network
make run             # start the application, wait for health, print the URL
make stop            # stop the application (ephemeral mode: wipes the in-RAM library)
make restart         # stop and start
make logs            # follow the logs (no question or document text is logged)
make benchmark       # hardware report, metrics windows, load driver, evaluation report in reports/
make bench-venv      # (network, optional) .venv for tools/extract-metrics.py and visualize-metrics.py
make architecture    # regenerate data/host/architecture.json
make demo-clean      # remove the demo handbooks and hide the Demo page
make clean           # remove data, models, .env, .venv, launcher and the locally built images
```

| Option | Default | Meaning |
| --- | --- | --- |
| `EPHEMERAL` | `0` | `make run EPHEMERAL=1` keeps the library and database in RAM only |
| `EXTRA_MODELS` | empty | Comma-separated optional models for `make prereq` (see [Models](./models.md)) |
| `SKIP_WARMUP` | `0` | `1` skips the model warm-up in `make prereq` |
| `WARMUP_TIMEOUT` | `1800` | Warm-up time limit in seconds |
| `BIND_ADDRESS`, `HTTP_PORT` | `127.0.0.1`, `8090` | Published address and port, set in `.env` (see [Access Application User Interface](./access-application.md#secure-configuration)) |

## First Start and Offline Starts

`make prereq` is the only step that needs a network, apart from the optional
`make demo-prereq`. It downloads the approved models at pinned revisions, converts them to
OpenVINO™ IR, and compiles them once for the configured devices. The compiled models are kept
in `data/chatqna/model_cache/`.

`make check`, `make run`, `make stop`, and normal sessions make no outbound connections. On
`make run`, Chat Q&A Core loads the models in the background (about a minute on the CPU). A model
moved to another device later, in Settings or by a benchmark, is compiled on its first start
there and then also kept. On an Intel® Core™ Ultra 7 356H without the warm-up, the first start
with every stage on the NPU takes about 65 seconds, and later starts about 20 seconds.

The FAISS index is saved to `data/chatqna/index` after every change, so a restart does not
re-index the library. The Backend re-ingests the stored originals only when Chat Q&A Core no
longer lists them, for example after a change of embedding model, in ephemeral mode, or after a
crash during a save.

## Readiness Check

`make check` is read-only and downloads nothing. Each failing item names the fix, and
`make run` refuses to start while a blocking item fails.

- **Host** — memory, free disk space, the Intel GPU and NPU drivers, the render group for
  containers, Docker Engine and the Compose plugin, and the generated `.env`.
- **Images** — every pinned container image is present.
- **Models** — the model cache holds every selected model at its pinned revision, with the NPU
  exports when an NPU is present, and the provenance check passes.
- **Default model placement** — the `DEFAULT_*_DEVICE` values in `.env` name devices that this
  machine has.

The **Prerequisites** page in the UI shows the same items plus live checks of the running
application (see the [Operator Guide](./operator-guide.md#prerequisites)).

## Changing Models and Devices

Pick the model and device for each stage on the **Settings** page. The change is validated,
Chat Q&A Core is restarted through the socket proxy, and the previous configuration is restored
if the new one fails.

| Change | Edit |
| --- | --- |
| Default device of a stage | `DEFAULT_LLM_DEVICE`, `DEFAULT_EMBEDDING_DEVICE`, `DEFAULT_RERANKER_DEVICE` in `.env` |
| Placements offered for each model | `config/xpu-matrix.yaml` |
| Approved models, revisions, and export settings | `config/models.yaml` (see [Models](./models.md)) |
| Default settings (limits, `MIN_RELEVANCE`, language) | `config/settings.default.yaml` |
| Prompts | `config/chatqna/` |
| Telemetry inputs | `config/metrics/telegraf.conf` |

To add an optional model, run `make prereq EXTRA_MODELS=<model id>`. Every model must pass the
provenance review in [Models](./models.md) before it is added to `config/models.yaml`.

## Troubleshooting

Start with `make check` (host) and the **Prerequisites** page (live checks). Each failed check
has a fix hint.

| Symptom | Cause | Fix |
| --- | --- | --- |
| `make run`: "prerequisites not met" | A blocking check fails | `make check` shows which one and how to fix it |
| Header shows "Starting" for minutes | Chat Q&A Core loads and compiles the models | Wait; `make prereq` compiles the models for the configured devices, but a model moved to another device compiles on its first start there. `make logs` shows progress |
| Questions wait with "indexing <manual>" | A manual is being indexed; Chat Q&A Core answers after it | Wait for the estimate; index large manuals before a session |
| Answer is always "Not found in the loaded manuals" | No indexed documents, or `MIN_RELEVANCE` too high | Check the Library; calibrate `MIN_RELEVANCE` with `make benchmark` |
| Upload rejected `no_text_layer` | Scanned PDF without text | OCR is not supported; use a PDF with a text layer |
| Upload fails at about 260 MB with `file_too_large` | Web server body limit | Split the manual, or raise both limits (Settings and `config/nginx/nginx.conf`) |
| Settings **Apply** ends in "failed" | The new configuration did not start, for example a device is not available | The previous configuration is restored; see `docker logs doc-assistant-chatqna` |
| GPU devices are disabled in Settings | No Intel render node or no render group access | Install the `xe`/`i915` driver; `make prereq` records the render group in `.env` |
| NPU shows "not present on this device" in Settings | No `/dev/accel` node with the `intel_vpu` driver, or no render group access | Use a kernel with the `intel_vpu` driver (Ubuntu 24.04 HWE); `make check` reports it |
| NPU shows "not installed" for an LLM in Settings | The NPU export (`<model>/npu/`) is missing from the model cache | Run `make prereq` on a machine with the NPU |
| `make check` or Prerequisites warns "Default model placement": not present | A `DEFAULT_*_DEVICE` value in `.env` names a device this machine does not have, for example `.env` copied from another machine | Delete the `DEFAULT_*_DEVICE` lines from `.env` and run `make prereq` again |
| Prerequisites warns "selected but not seen" under "OpenVINO devices seen by chatqna-core" | The device node or driver is missing inside the container | Check the GPU/NPU driver with `make check`, or pick another device for that stage in Settings |
| Answers or indexing fail with `ZE_RESULT_ERROR_UNKNOWN`, then `ZE_RESULT_ERROR_DEVICE_LOST` | NPU MMU translation fault (Intel® Core™ Ultra Series 3). The NPU stays unusable for Chat Q&A Core until it restarts | `journalctl -k \| grep intel_vpu` shows `MMU EVTQ 0x10 Translation fault`. Run `make restart`, or **Apply** in Settings. If it happens again, select GPU or CPU for that stage |
| Metrics panel shows "n/a" for power, frequency, or temperature | No RAPL or hwmon access (VMs, some kernels) | Expected in VMs |
| "Connection to the backend lost" | The Backend restarted, or the network changed | The UI reconnects on its own; see `make logs` |
| `make prereq` fails at the model download | No network, or the proxy is not set | Set `https_proxy` and run it again; completed models are kept |
| Provenance check fails | A model that is not in the allowlist is in the cache or the configuration, or the image contains model files | Remove it (`make clean` removes the cache) and use an approved model |

## Tests

Create the development environments once (needs network access):

```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && cd ..
cd ui && npm ci && cd ..
```

Then run the checks:

```bash
make test            # Backend pytest, UI vitest, and eval set validation
make test-ui-layout  # UI layout checks at 1280x720, 1920x1080 and phone sizes (Playwright)
```

- `make test` needs neither the running application nor a GPU or NPU.
- `make test-ui-layout` runs against mocked API responses and writes screenshots to
  `ui/test-results/`.
- See [AGENTS.md](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/soldier/applications/documentation-assistant/AGENTS.md) for the architecture boundaries, pins, and rules that every
  change must keep.
