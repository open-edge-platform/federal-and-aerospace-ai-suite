<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Operate the Handheld Multi-Modal application with Make: lifecycle commands, startup timing reports, readiness checks, offline copies, model and pipeline changes, troubleshooting, and tests.
   :keywords: Handheld Multi-Modal, Make, lifecycle commands, startup timing, readiness check, offline bundle, model changes, troubleshooting, tests
```
hide_directive-->

# Application Operations

Run the commands from the `handheld-multi-modal` directory. The Makefile owns setup and the
application lifecycle; the Backend starts and stops the DL Streamer Pipeline Server pipelines
through its REST API, so no manual pipeline launcher is needed. Run `make` on its own for
the command list.

## Lifecycle Commands

```bash
# Deploy with your own cameras
make prereq             # check host tools and devices; accept licenses; download YOLO26s INT8
make up                 # start everything (includes prereq), no cameras: add them in the console
# Deploy with the demo camera feeds
make demo-prereq        # prereq + download and prepare the demo videos
make demo-up            # start everything plus looping demo cameras
make demo-mission       # optional: load the example mission document

make status             # services and per-camera feed health (alias demo-status)
make stop               # stop every service, including DLSPS (alias demo-stop)
make demo-up            # run again to restart (make stop first for a full restart)
make pipelines-restart  # Backend + DLSPS only; language models stay loaded
make speech-device TTS_DEVICE=GPU  # move SpeechT5 to GPU; TTS_DEVICE=CPU restores the default
make down               # remove containers; keep models, history, TLS (alias demo-down)

make clean              # down + remove generated per-device configuration
make clean-demo         # remove demo videos and publisher containers
make clean-history CONFIRM=yes  # tracks, evidence images, rules, alerts, mission documents
make clean-all CONFIRM=yes      # everything above + models, caches, TLS keys
```

`clean-history` and `clean-all` refuse to run without `CONFIRM=yes`. Container images are
downloaded on the first start or imported from the bundle and are never deleted on the machine.
Camera crops are owned by a container user; if no application image is left to delete them,
the command finishes and prints the `sudo rm -rf` command to run.

| Option | Default | Meaning |
| --- | --- | --- |
| `CAMERAS` | `2` | Demo cameras for `demo-up`: `1` or `2`; add more in the console |
| `TTS_DEVICE` | `CPU` | SpeechT5 device, `CPU` or `GPU` |
| `ASSET_ROOT` | application directory | Root for `data/` and generated `config/` |
| `WAIT_SECONDS` | `360` | Video and telemetry readiness budget, in seconds |
| `MODEL_WAIT_SECONDS` | `5400` | YOLO download and export budget, in seconds |
| `AI_WAIT_SECONDS` | `5400` | Chat Q&A, Whisper, and SpeechT5 readiness budget, in seconds |

Pass the same overrides to later Make commands, for example
`make demo-up ASSET_ROOT=/path/to/assets CAMERAS=1`.

- `make up` starts with the demo cameras off and hidden. Add cameras in the console under
  **Cameras**. Console-added cameras persist across restarts.
- `make demo-up` also enables the demo cameras, starts their publishers, and waits for fresh
  detections and annotated video.
- Both drain existing pipelines first. A failed startup stops the application and exits with a
  non-zero code; it never substitutes another model or device.
- `make speech-device TTS_DEVICE=GPU` changes only SpeechT5 and recreates only its container.
  Camera configuration, video pipelines, the Backend, and other services stay unchanged.
  The application must already be running; stopped or incomplete deployments are rejected
  without changing settings. Use `TTS_DEVICE=CPU` to switch back.

## First Start and Offline Starts

On the first start, Make starts the stock Model Download microservice, exports YOLO26s INT8
OpenVINO™ Intermediate Representation (IR), and verifies it against the approved digests in
`config/dlsps/detector-profile.json`. `make demo-prereq` also downloads checksum-pinned demo
videos: the intel-iot-devkit `person-bicycle-car-detection.mp4` sample (CC BY 4.0) and the
Xiph.org `pedestrian_area` test sequence from Wikimedia Commons (CC0). Chat Q&A, Audio Analyzer,
and Text To Speech download and convert their own models through their unmodified stock services.

`make up` and `make demo-up` pull all images first, then start Chat Q&A, Audio Analyzer, and
Text To Speech before preparing YOLO26s and the demo videos, so their model downloads overlap.
On a first start this shortens startup but raises peak RAM, CPU, and network use. Run
`make prereq` or `make demo-prereq` first to prepare the detector and videos on their own.

Later starts need no Internet access: caches are verified and loaded, and Chat Q&A starts in
offline mode once all its models are cached and exported. If `backend/` changed but the Backend
image rebuild cannot reach the registry, Make starts the previously built image and prints a
warning. A changed `backend/requirements.txt` or a model change in `config/` needs Internet
access again.

`config/devices.yaml`, `config/speech/tts.env`, `config/mediamtx.yml`, and `config/tls/`
are generated per device under `ASSET_ROOT`. The Backend reads the speech device selection
without restarting. Tracked configuration is not modified.

## Startup Timing Reports

`make up` and `make demo-up` end with one line: `Startup finished after 29m 06s` (or `failed after`).
That needs nothing but the shell. For a per-service breakdown, add `TIMING=yes`:

```bash
make demo-up TIMING=yes
```

When it finishes (also after a failed start), a short summary is printed with the report path. Open
`ASSET_ROOT/startup-timings/latest/report.md`.

The report answers "what took so long?": a headline naming the kind of work that took longest (for example container
image downloads, with size and speed), a **Time by activity** table, a **Time by service** table, a chart of when each service was busy, the biggest
steps per service, and a collapsed list of every timed step. Paste `timing.sh summary` into a
cycle report; other tools read `summary.json` next to `report.md`.
Reports contain no environment values, commands or raw container logs, and live outside
`data/`; `make clean-all` removes them.

Compare two starts:

```bash
tools/startup-timing/timing.sh compare startup-timings/<older run dir> startup-timings/latest
```

Everything else (more detail with `--explain`, adding timing to other applications, how to
read "unavailable") is in
[`tools/startup-timing/README.md`](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/handheld-multi-modal/tools/startup-timing/README.md).

## Readiness Check

`make check` is read-only and downloads nothing. Each failing item names the command that fixes
it, and the target exits with a non-zero code until all items are ready.

- **Images** — every Compose image is present and the Backend image matches `backend/`.
- **Models and demo videos** — YOLO26s INT8 matches an approved hash, demo videos match their
  checksums, and every Chat Q&A, Whisper, and SpeechT5 OpenVINO model is complete.
- **Application** (only once started) — every container runs; each enabled camera has fresh
  detections and live annotated video; telemetry arrives; the LLM answers a short question;
  SpeechT5 synthesizes a sentence and Whisper transcribes it.

Items marked `--` are needed only by `make demo-up` and never fail the check.

## Copy to Another Device (Offline)

Prepare one device with Internet access (`make demo-up` once), then copy the application to
any number of devices without Internet access:

```bash
# On the prepared device (about 63 GB)
make bundle BUNDLE=/media/usb/handheld

# On the other device: Docker, Make, Python 3, curl, and OpenSSL installed
tar -xf /media/usb/handheld/source.tar
cd handheld-multi-modal
make bundle-load BUNDLE=/media/usb/handheld
make check                                     # every item should be ok
make demo-up                                   # no Internet access needed
```

| File | Contents |
| --- | --- |
| `images.tar` | `docker save` of every image in `images.txt`, including the built Backend |
| `images.txt` | The tagged images Compose uses |
| `source.tar` | The application source (committed files when run from a Git checkout) |
| `assets.tar` | Chat Q&A models, YOLO26s INT8, and demo videos |
| `volumes.tar` | Whisper and SpeechT5 models and caches (Docker volumes) |
| `SHA256SUMS` | Checked by `bundle-load` before anything is restored |

`IMAGES=no` skips `images.tar` when images are copied separately. History, mission documents,
alert rules, TLS keys, and detected device settings are not copied; each device creates its own
on the first start.

## Change Models and Pipelines

| Change | Edit |
| --- | --- |
| Detector device (CPU, GPU, or NPU) | `DLSPS_CONFIG_VARIANT` (default `npu`) |
| Chat prompt template | `config/chatqna/config.yaml` |
| Evidence priority classes | `evidence_priority_classes` in `config/backend/backend.yaml` |
| Concepts the detector cannot report | `unsupported_concept_terms` in `config/backend/backend.yaml` |
| Camera location and coverage | Per-camera `description` in `config/backend/backend.yaml` |
| Mission upload limits | `mission_max_upload_mb`, `mission_max_pdf_pages`, `mission_max_docx_uncompressed_mb` in `config/backend/backend.yaml` |

To swap the detector model:

1. Update the download request in `config/model-download/yolo26s.json`.
2. Update `config/dlsps/detector-profile.json`: `pipeline_model`, the approved XML/BIN digests
   in `artifact_sets`, and the ordered `classes`.
3. Update the model path in each `config/dlsps/*/config.json`.
4. Record the model source and license in `third-party-components.spdx`.
5. Restart. The Backend refuses to start if the pipeline model path, IR digests, or exported
   class metadata disagree with the profile.

## Troubleshooting

- **Camera shows Starting, No frames received, or Signal lost** — check that the publisher or
  network camera sends H.264 RTSP to the address shown in **Cameras**, then run `make status`.
- **Annotated video stops or a pipeline is stuck** — run `make pipelines-restart`. It restarts
  the Backend and Deep Learning Streamer Pipeline Server (DL Streamer Pipeline Server)
  together without reloading the language models. Do not restart the Backend container alone
  with `docker restart`.
- **Video is unplayable** — the annotated video is H.264 over WebRTC; the browser must support
  H.264. For remote access, see [Remote Access Through an SSH Tunnel](access-application.md#remote-access-through-an-ssh-tunnel).
- **A model card shows Starting** — the service has not answered yet; on the first start it may
  still be downloading or converting its model (up to 90 minutes).
- **Startup fails behind a proxy** — include `localhost,127.0.0.1` in `no_proxy` and `NO_PROXY`;
  see [Verify Existing Proxy](../ai-playground.md#verify-existing-proxy).

## Tests

```bash
make test           # Backend checks in the Backend image against this directory
make test-ui        # browser checks in headless Firefox
make test-assets    # asset preparation and Make dry-run checks
make test-fuzz      # REST API fuzzing of the Backend (see backend/FUZZING.md)
make test-history   # history query checks against the running demo (needs demo-up)
make test-coverage  # Backend checks with a line coverage gate (COVERAGE_MIN, default 75)
make test-crops     # crop producer checks in the pinned DLSPS image; no NPU needed
make test-crops-live  # real NPU and VA crop path inside the running DLSPS service
```

For scheduled (for example weekly) runs, use the two suites:

```bash
make -k test-all    # offline: test-coverage, test-crops, test-assets, test-ui
make -k test-live   # running application: test-history, test-crops-live
```

- Every test runs in a container; the host needs only Docker and Make. The offline tests use
  `handheld/backend:test`, built from the Backend Dockerfile's `test` stage (Python
  dependencies, coverage, Make, headless Firefox ESR, and a pinned geckodriver). Building it
  the first time needs Internet access.
- `test-all` does not need the started application, models, or network access.
- `test-live` needs `make up` or `make demo-up` first; `test-history` expects the demo cameras.
- Each test target prints one `PASS` or `FAIL` line. Its full output, including the
  failure-path logs the checks provoke on purpose, is shown only when it fails;
  `TEST_VERBOSE=1` always shows it.
- `-k` runs every check even after one fails; Make still exits non-zero.
- `COVERAGE_OUTPUT=<dir>` writes `coverage.xml` for CI reporting, including when the
  coverage gate fails.
