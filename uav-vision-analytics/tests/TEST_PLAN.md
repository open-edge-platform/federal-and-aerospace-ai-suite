<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Test plan: UAV Vision Analytics and UAV Ground Station (standalone)

## Scope

In: the Vision Analytics stack (nginx, DLSPS, pipeline manager, broker, PX4, mavlink-router, metrics), the camera
file and its parser, the pipelines, the telemetry overlay, the Ground Station (backend, relay, natural-language search,
summary), the user guides, all how-to-customize guides, and the agent skills.

Out: the UAV Mission Compute SDK and the SDK deployment mode (to be removed; no test depends on it), other
applications in the repository, the DLSPS image itself.

Principles: positive and negative cases for every input; a finding stays red (no `xfail`) until fixed; the suite
never edits application files; live tests only use stream paths `uav-test-*` and delete what they start; anything
heavy, disruptive or hardware-bound is opt-in and says why it skipped.

## Structure and when each tier runs

| Tier | Folder | Tests | Runs on | Time |
| --- | --- | --- | --- | --- |
| static | `static/` | 397 | `make test` (every change) | seconds |
| docs | `docs/` | 373 | `make test` | seconds |
| skills | `skills/` | 123 | `make test` | seconds |
| unit | `unit/` | 768 | `make test` | seconds |
| package | `package/` | 46 | `make test` | about 20 s (builds and unzips the ZIP) |
| live | `live/` | 139 | `make test-live`: a deployed stack | under 4 min together with customize; no test takes more than 40 s |
| customize | `customize/` | 202 | `make test-live` | see live |
| e2e | `e2e/` | 17 | `make test-e2e`: release candidate, fresh machine | model export, image pulls and stack starts: long |

`make test` runs about 1700 tests in under a minute. Every test has a 120 s limit (`pytest.ini`); the longest live wait is 100 s.

Which tiers a change needs:

| Change | Run |
| --- | --- |
| any file | `make test` |
| a guide or skill | `make test` (docs, skills) |
| `docker-compose-*.yml`, `configs/nginx`, `.env.example`, `Makefile` | `make test`, then `make test-live` |
| `scripts/camera_config.py`, `cameras-pymavlink.yaml`, `config-*.json` | `make test`, `make test-live` |
| `scripts/mavlink_pipeline_manager.py` | `make test`, `make test-live` |
| `gvapython/telemetry-overlay-pymavlink.py` | `make test`, `make test-live` |
| `uav-ground-station/backend` or compose | `make test`, `make test-live` |
| a new DLSPS image tag | `make test-all` |
| a release candidate | `make test-all`, then `make test-e2e` on a clean host |

The `customize` tests follow the customization guides on the running stack, so they run with `make test-live`.

## Scenario catalog

### static (files only)

- Hygiene and layout: required files, scripts executable and parsing, Python compiles, YAML and JSON parse, SPDX
  headers, no secrets in sources, `.env.example` holds no credentials, generated files are git-ignored and untracked.
- Compose: services, ports bound to an address and unique per stack, images pinned, `expose` unused, bind-mount
  sources and build contexts exist and stay inside the application folder, every `${VAR}` has a default or an
  `.env.example` entry and no orphan entries, `docker compose config` valid, `no_proxy` never starts with a comma.
- Cross-component: the ground station recognises every pipeline and default camera, caption topic limits agree,
  ports nginx publishes are the ones the ground station defaults, QGroundControl UDP, one DLSPS / metrics / VSS tag
  everywhere (compose, `.env.example`, guides) in one release line.
- nginx and MQTT: HTTP to HTTPS, modern TLS, security headers, routes the guides use, RTSP and MQTT passthrough,
  upstreams equal the compose ports, anonymous listener, mavlink-router endpoints, PX4 airframe hook.
- Pipelines: unique names following the naming scheme, entry shape, placeholders and parameters agree, every
  parameter validated, device in the name equals the device in the string, source element matches the deployment,
  overlay script exists, captioning publishes to MQTT with the documented parameters, DLSPS rc3 metadata contract,
  the caption branch is throttled, schema patterns equal the parser's patterns, model-path patterns reject `..`,
  every device combination has a pipeline.
- Makefiles: documented targets exist and are listed by `help`, dry runs of VA and GS targets, `start-rtsp`,
  `check-cameras`, `cameras-status`, `pymav-up` (builds only when images are missing, never forces a pull),
  `make init` writes every variable the compose files need.

### docs

- Every relative link and anchor; every index page lists its guides; no orphan page.
- Every file, make target, environment variable, port and image tag named in a guide exists in the code.
- Every shell, JSON and YAML snippet parses; every REST example uses a real route, method and parameter;
  `curl` examples use the published address and no proxy.

### skills

- Front matter, referenced files, evals, example prompts; no `localhost` / `127.0.0.1` in `https://`, `http://` or `rtsp://`
  examples for a published endpoint (use the host address; the in-container `:8081` is the only exception).
- Paths (`skills/test_skill_paths.py`): every file a skill names exists, written from the repository root as an agent follows it
  (`uav-vision-analytics/docs/user-guide/uav-vision-analytics/...`, never `docs/user-guide/...`), `#anchors` match a heading, `../`,
  `references/`, `scripts/` and `configs/` paths resolve. A negative test keeps the old wrong shapes detected.
- Rules in a skill equal the code: camera id, prompt, model path and video patterns, the VLM never on the NPU, one
  source per camera, MinIO length rules, VSS score ranges, `0` disables a filter, device lists.
- Evals check against the compose file, pipelines, manager and overlay (services, published ports, instance-id
  delete, ARM re-read, self-contained build context, pinned ultralytics).
- `validate_e2e_uav_app.sh`: valid bash, executable, every make target, container, variable, route, payload, pipeline
  name and flag it uses exists; it is what `e2e/` runs.

### unit

- Camera file: schema, every field, boundaries, unknown keys, duplicates, one source, live-camera settings, the shipped
  files; request builder for every device × captioning × source combination; CLI (`check`, `schema`, exit codes).
- Pipeline manager: start order, readiness wait, retry then give up, rejected request, unreachable server, NPU skip,
  stop, ARM and DISARM from MAVLink and MQTT, heartbeats of other systems ignored, broken edit keeps the working
  configuration, `--status` and `--start-now`.
- Overlay: telemetry parsing, text lines, missing data, region drawing.
- `make init` and scripts.
- Ground Station: camera discovery, relay path create/patch/status, sessions, caption log, UAV naming, summary and PDF,
  VSS search filtering and scoring, live sync, UI settings, Makefile targets (device and credential checks).

### live (deployed stack)

- Stack: containers up and healthy, no restart loop, 301 to HTTPS, TLS 1.2+ only, security headers, only nginx and
  mavlink-router publish ports, DLSPS and broker unreachable directly, registered pipelines and schemas equal the
  config, MQTT round trip through nginx, unknown RTSP path.
- Pipelines: start returns a 32-hex id, RUNNING with frames, request echoed, H.264 on 8555, stop and stream goes
  away, two in parallel, a used stream path ends in ERROR, DELETE by unknown id is 400 and by name does nothing,
  the rc3 metadata contract (inside accepted, five outside forms rejected), bad destination, bad JSON, unknown
  pipeline, pattern violations start nothing, missing video ends in ERROR, GPU and NPU variants, captions on
  the requested topic, caption topic outside the namespace refused.
- Manager (disruptive): `--start-now` runs every enabled camera with the pipeline and parameters the file selects,
  `--status` shows no mismatch, a second start leaves the streams alone, SIGTERM stops the cameras, a bad `--config`
  fails cleanly.
- Ground Station: dashboard and assets served, source and secret files not served, runtime config, sessions,
  detect-pipelines (reachable, unreachable, missing host), host and camera input validation on every route,
  pipeline info, relay path (idempotent, one path per host), caption-topic namespace, SSE metrics, PDF summary,
  search status, sources, live sync, search input checks, playback path traversal, missing frame.

### customize (extra)

- Cameras file: every device choice gives a request the registered pipeline accepts; caption length and prompt limits;
  names, stream paths, topics; own detection model path rules (inside `models/`, `.xml`, no `..`); own video kinds;
  one source; live-camera device nodes; RTSP source and `{uav_id}`; overlay switch; disabled camera; instance sharing.
- Own video: `convert_video.sh` output codec, container, size, rate, frame count, keyframes, loop point, naming,
  `--force`, every wrong option; the file runs as a camera source in the container.
- Pipelines file (on copies): change a property, add a parameter, add a pipeline, a missing pipeline is named by
  `check-cameras`, names outside the convention are not selectable, the guide's parameter tables equal the file.
- Detection log: JSON lines written below `resources/`, copied out with `docker cp`, telemetry lines have
  confidence 0, several writers on one file.
- Device matrix on the stack (hardware skips), overlay on and off, caption length and prompt (heavy).
- Benchmark script: help, every option of the guide exists, bad values refused.

### package (ZIP the guides tell a user to install)

`package/test_zip_package.py`: the release URL is the one in every guide and answers (curl, byte range, `PK` header; a wrong tag gives
404); the guide's own `curl -OjL` and `unzip` commands, run as written in an empty folder, give `uav-vision-analytics/` and
`uav-ground-station/`; the ZIP built by `make uav-mission-apps` holds both applications and their guides, and no `tests/`, `.env`,
TLS keys, venv, models, caches or `.git`; every tracked file is in it; rebuilding replaces it; unzipped into a path with spaces,
`make -n` resolves the documented targets and `make init` writes `.env` (HOST_IP / VIZ_HOST_IP) and keeps a user's edits.

### e2e

`e2e/validate_e2e_uav_app.sh` is the skills-validation script and the CI journey: models (`make model` on a fresh virtualenv), stack
up, nginx to DLSPS, registered pipelines, camera file check (the shipped file, or one CPU camera when captioning is off), one
pipeline through REST + RTSP + MQTT, the pipeline manager, ground station (and VSS) up, relay path, **a real browser
(`e2e/dashboard_stream_check.py`, Playwright) that connects the UAV on the dashboard and waits for the camera's `<video>` to have a
size and a running clock**, camera discovery, clean teardown. It writes each PASS/WARN/FAIL line to `E2E_RESULT_FILE`;
`e2e/test_e2e_validation.py` runs it once and gives one report row per check, a failed run lists the last log lines.
`E2E_APP_ROOT` points it at an unzipped package, which is what CI does. It edits only the ground station `.env`
(`VIZ_COMPANION_HOST`, and with VSS the device variables, as the guide does) and runs the applications' own make targets. Choices
come from `DET_DEVICE_CHOICE`, `CAPTIONING_CHOICE`, `GROUND_STATION_CHOICE`, `GS_VSS_DEVICE_CHOICE`, `E2E_KEEP_STACK`,
`E2E_DASHBOARD_STREAM`, `E2E_PYTHON`.

## The validation team's 88 manual cases

| Cases | What | Covered by |
| --- | --- | --- |
| 1-4 | `make init`, `model`, `pymav-up`, `vlm-model` | `e2e/`, `unit/va/test_make_init.py`, `static/test_makefiles.py` |
| 5-11, 22-30 | standalone Option A (managed RTSP) and B (REST) on CPU, GPU, NPU, looped file, RealSense | `live/test_live_va_manager.py`, `live/test_live_va_pipelines.py`, `customize/test_cust_live.py` (device matrix; GPU and NPU need those devices) |
| 12-17, 31-36 | MAVSDK path on CPU, GPU, NPU | `static/test_uavsdk_mode.py` (CPU, GPU and NPU pipelines identical but for device; RTSP source; proxy variables), `unit/va/test_camera_matrix.py` (SDK cameras file) |
| 18-21 | PTL platform, benchmarking | `customize/test_cust_scripts.py` (benchmark script); the platform itself is hardware |
| 37, 40, 41 | search videos, flight summary, search tab | `live/test_live_gs.py` (search, summary PDF), `unit/gs/test_gs_vss_search.py`, `unit/gs/test_gs_vss_live_sync_reconcile.py`, `unit/gs/test_gs_summary.py` |
| 38 | two UAV hosts at once | `unit/gs/test_gs_sessions.py`, `live/test_live_gs.py` |
| 39 | ground-station guide and services | `docs/test_gs_guide_matches_compose.py`, `live/test_live_gs.py` (services running and healthy, 8 VSS containers) |
| 42 | long runs | `customize/test_cust_live.py` (several pipelines, one log); not a 12 h run |
| 43, 44 | camera file errors, `.env` changes | `unit/va/test_camera_config_*.py`, `unit/va/test_camera_config_main.py`, `static/test_hygiene.py` |
| 45-47 | live captioning on three platforms | `live/test_live_va_pipelines.py` (caption on MQTT), `unit/gs/test_gs_naming_and_captions.py`; the platforms are hardware |
| 48-80 | each of front, bottom, back camera: enabled, overlay, video, device, captioning on/off, caption device, tokens, prompt | `unit/va/test_camera_matrix.py` (every setting, every camera, and that no other camera changes), `customize/test_cust_cameras.py`, `customize/test_cust_live.py` |
| 81-83 | SDK nadir, forward, rear cameras | `unit/va/test_camera_matrix.py`, `static/test_uavsdk_mode.py` |
| 84, 85 | edgepack blueprint, open network | outside this repository |
| 86 | RealSense camera | `static/test_pipeline_contract.py` (RealSense pipelines); the camera is hardware (`needs_camera`) |
| 87 | documentation | `docs/` (links, files, snippets, targets, REST examples, ground-station guide) |
| 88 | objects detected in the UI | `customize/test_cust_live.py::test_objects_are_detected_in_each_sample_video`, `e2e/` (dashboard in a browser) |

Cases 12, 15, 39, 41, 49, 87 and 88 were reported failed. What was found: case 12 and 15 could not be reproduced without the SDK; the
MAVSDK CPU pipeline runs at about 28 fps on a test RTSP stream. A pipeline server behind a proxy crashes with a segmentation fault when the
RTSP host is not in `no_proxy`; this is now in the troubleshooting guide and a test keeps the compose file's `no_proxy` right. Cases 39, 41,
87, 88 and 49 pass in the suite with the ground station started with `make up-vss`; the exact failing step was not given.

## Report

Each run writes `report.html`, `report.md`, `report.json` and `junit.xml` (see [README.md](README.md)): per test its
status (passed, failed, error, skipped with the reason), tier, duration, markers, first line of the test's
docstring and the failure text; per tier a summary; the environment (tree, commit, command, GPU/NPU/Docker, image).

## Findings

Found by the suite and fixed in this branch (each has a test): the pipeline schema patterns accepted `..` in a model path; `GET
/api/summary.pdf` put an unvalidated `host` into the file name; `uav_camera_npu*` pipelines were started without an NPU; four
files lacked the SPDX header; skills named guide paths that do not exist from the repository root, `/tmp` metadata paths (rejected by
DLSPS), and `localhost` for endpoints published on the host address; `scripts/mavlink_listener.py` was in no guide; the guide-path test
skipped every path containing "custom" (so `how-to-customize/` paths were never checked); **`make model` failed on a fresh machine**
(torch 2.16 has no `torch.jit.trace`; found by the e2e run on a clean unzip, now pinned).

Also fixed after running the live and customize tiers on this branch: `calc_stream_density.sh --list-pipelines` printed nothing and exited 0 for an
unreachable server (now an error, exit 1); a second pipeline manager aborted the running cameras (one manager per container, a second
one refuses to start); the guide and two skills said a pattern violation is answered with `400` (the pipeline server answers `500 Unexpected error`).

Also fixed: `docker-compose-pymavlink.yml` built `mavlink-router` from `../uav-mission-compute-sdk/...`, so deleting the SDK folder broke `make pymav-up`. The app now builds it from its own `configs/mavlink-router/Dockerfile`; the two tests that tracked this (`xfail`) pass.

Not tested because not possible on every machine: real camera input (`needs_camera`), NPU/GPU on hosts without them,
Gemma and other model downloads (`heavy`), the e2e script in the PR run on a GPU/NPU host (CI runs it CPU-only on a hosted runner).
