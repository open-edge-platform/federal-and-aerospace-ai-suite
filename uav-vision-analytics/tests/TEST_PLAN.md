<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Test plan: UAV Vision Analytics and UAV Ground Station

## Scope

**In scope:** the Vision Analytics stack (nginx, DL Streamer Pipeline Server, pipeline manager, MQTT broker, PX4
simulator, mavlink-router, metrics), the cameras file and its parser, the pipeline definitions, the telemetry overlays,
the Ground Station (backend, H.264 relay, video search, flight summary), the user and customization guides, the agent
skills and the release ZIP.

**Out of scope:** the UAV Mission Compute SDK, other applications in the repository, and the pipeline-server image
itself (it is exercised through the application, not tested on its own).

## Principles

- Every input has positive, negative and boundary cases.
- A known bug is a failing test, never a skipped one.
- The suite never edits application files; a run that changes a tracked application file fails.
- Live tests only start pipelines on `uav-test-*` stream paths and delete them afterwards.
- Hardware-bound tests declare what they need and report the reason when the host lacks it.
- Optional features (captions, video search) follow the profile: tested when present (`auto`), left out (`light`), or
  required (`full`). The live tier tests the image tags of the checkout, never a stale local `.env`.
- Every test finishes within 120 s.

## Tiers

| Tier | Folder | Runs in | Needs |
| --- | --- | --- | --- |
| static | `static/` | `make test`, every pull request | files only |
| docs | `docs/` | `make test` | files only |
| skills | `skills/` | `make test` | files only |
| unit | `unit/va`, `unit/gs` | `make test` | nothing (in-process fakes) |
| package | `package/` | `make test` | `zip`, `unzip`; network for the published-package checks |
| live | `live/` | `make test-live`, label `run-live-tests` | running stacks |
| customize | `customize/` | `make test-live` | running stacks |
| e2e | `e2e/` | `make test-e2e`, nightly | Docker, Internet; replaces both stacks |

## Scenarios

### static

- Required files, executable scripts, every script, YAML and JSON file parses; SPDX headers; no secrets or credentials
  in sources or `.env.example`; generated files are ignored and untracked.
- Compose: published ports bound to `HOST_IP` and unique, images pinned, bind mounts and build contexts exist inside the
  application folder, every `${VAR}` has a default or an `.env.example` entry, `docker compose config` is valid.
- One pipeline-server, metrics and VSS tag across compose files, `.env.example` and guides; the ground station knows
  every pipeline and default camera of Vision Analytics.
- nginx: HTTP→HTTPS, TLS 1.2+, security headers, the routes the guides use, RTSP and MQTT pass-through.
- Pipelines: naming scheme, parameters and placeholders agree, device in the name equals the device in the pipeline,
  schema patterns equal the cameras-file parser's, model paths refuse `..`, metadata paths stay below `resources/`,
  every device combination has a pipeline.
- Makefiles: documented targets exist and are listed by `make help`; `make init` writes every variable compose needs.
- Workflows: actions pinned, permissions minimal, required gate wired.

### docs

- Every link and anchor resolves; every guide is in its index.
- Every file, make target, variable, port and image tag a guide names exists.
- Every shell, JSON and YAML snippet parses; every `curl` example uses an existing route, method and parameters.

### skills

- Front matter, referenced files and examples are valid; every path a skill names exists from the repository root.
- Rules a skill states (id, prompt, model path, video, device and search limits) equal what the code enforces.
- The e2e validation script uses only existing targets, containers, variables, routes and pipelines.

### unit

- Cameras file: every field and boundary, unknown keys, duplicates, one source per camera, live-camera settings, RTSP
  sources, non-UTF-8 files; the start request for every source × detection device × captioning device; the CLI.
- Pipeline manager: start order and readiness wait, retry after the old instance stopped, rejected and unreachable
  server, NPU skip, stop, ARM/DISARM from MAVLink and MQTT, foreign heartbeats, broken edits keep the working
  configuration, `--status`, single-instance lock.
- Telemetry overlays: telemetry parsing, malformed and null values, drawn text.
- `make init` and helper scripts with stubbed host tools.
- Ground station: camera discovery, relay paths, sessions and keep-warm lifecycle, metrics and caption streams, input
  validation, VSS search filtering and scoring, live sync scheduling, flight summary and PDF, previews, Makefile targets.

### package

- The guides point at the published package and their `curl`/`unzip` commands work as written.
- The built ZIP holds both applications and their guides, and no tests, `.env`, TLS keys, virtual environments, models
  or caches; it unzips into a path with spaces and `make init` works there.

### live

- Stack: containers healthy and not restarting, only nginx and mavlink-router publish ports, TLS and headers,
  registered pipelines equal the configuration, MQTT round trip, detection on every inference device the host has.
- Pipelines: start, RUNNING with frames, H.264 on RTSP, stop; parallel pipelines; invalid names, parameters, JSON,
  destinations and model paths are refused; captions on the requested topic.
- Pipeline manager: `--start-now` runs every enabled camera as the file asks, `--status` agrees, a second manager is
  refused, SIGTERM stops the cameras.
- Ground station: dashboard and API, input validation on every route, relay, metrics stream, summary PDF, search.
  Both deployments: `make up` (search off, its routes 404) and `make up-vss` (search on, VSS containers running).

### customize

Each customization guide on the running stack: camera choices, own detection model and video, `convert_video.sh`,
pipeline edits (on copies), detection log, overlay, caption length and prompt, benchmark script options.

### e2e

`e2e/validate_e2e_uav_app.sh` on a fresh tree: `make init`, `make model`, both stacks up, one pipeline over REST, RTSP
and MQTT, the pipeline manager, the ground station relay and the camera playing in a real browser, clean teardown. `GROUND_STATION_CHOICE=basic` deploys
the ground station with `make up`, `vss` with `make up-vss` (and checks the VSS device settings).
`e2e/test_export_environment.py` checks the model-export environment installs exactly the pinned packages and the
exported model loads on every device.

## Not covered

- Real camera input and devices the test host does not have.
- Long-duration (multi-hour) runs.
- Hardware platforms and performance targets (use the benchmark scripts).
