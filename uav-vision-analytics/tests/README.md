<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Tests of UAV Vision Analytics and UAV Ground Station

This suite checks the standalone applications: the Vision Analytics stack (`uav-vision-analytics`) and the Ground
Station (`uav-ground-station`), their guides, customization guides and agent skills. It never edits application
files, and nothing here is shipped: the top-level `Makefile` leaves `uav-vision-analytics/tests/` out of the ZIPs.

The UAV Mission Compute SDK is not tested here, and no test depends on it (`mavlink-router` is built from `uav-vision-analytics/configs/mavlink-router`).

## Run

```bash
cd uav-vision-analytics/tests
make test         # offline, under a minute: static + docs + skills + unit + package. What a pull request runs
make test-live    # stacks running (make pymav-up here, make up-vss in the ground station): REST, RTSP, MQTT, search, guide scenarios
make test-e2e     # a fresh install as the guides say; replaces both stacks
make test-all     # make test, then make test-live
make report       # where the last report is
```

`make help` lists every target. Pass pytest options with `ARGS`, for example `make test ARGS="-k camera -x"`.
The first run creates `.venv` and installs `requirements.txt`.

| Target | What it covers | Needs |
| --- | --- | --- |
| `test` | static, docs, skills, unit, package | `make`, `zip`, `unzip` (Docker only for `docker compose config`) |
| `test-static` / `-docs` / `-skills` / `-unit` / `-package` | one tier of `test` | as `test` |
| `test-live` | `live/` and `customize/` on the running stacks: nginx, REST, RTSP, MQTT, pipelines, manager, ground station, search, the guides' scenarios. **Starts and stops the cameras** | stacks up; `make up-vss` for the search tests; VLM models for the caption tests |
| `test-e2e` | a fresh install: unzip, `make init`, `make model`, deploy, pipeline, ground station, dashboard in a browser | Docker, Internet; **replaces both stacks** |
| `test-all` | `test`, then `test-live` | as both |
| `test-coverage` | line + branch coverage of the Python code the unit tests run; HTML in `reports/coverage/` | as `test` |

How `live`, `customize` and `e2e` differ: `live` checks single behaviours of a stack that is already running (an API answers, a
stream is H.264, a bad value is refused). `customize` follows the customization guides step by step on that stack (edit the camera
file, change a model, use your own video). `e2e` is the first-time user: nothing is installed yet, it builds the models and brings
both stacks up from the ZIP.

Tests that need GPU, NPU, a camera, Docker, Internet, heavy models or permission to stop cameras skip themselves
and say why (`UAV_TESTS_HEAVY=1`, `UAV_TESTS_DISRUPTIVE=1`, `UAV_TEST_CAMERA_DEVICE=/dev/...`). Nothing is skipped
silently: the skip reason is in the report.

Where the stack is looked up for live tests: `HOST_IP` / `UAV_GS_URL` in the environment, then the `.env` files,
then Docker's port map. A different checkout than this one is tested with `UAV_SUITE_ROOT=/path/to/federal-and-aerospace-ai-suite`.

## CI: pull requests

`.github/workflows/uav-tests.yaml` runs when a PR touches `uav-*`, the top-level `Makefile` or the workflow:

| Job | Runs |
| --- | --- |
| `pr-suite` | `make test` (offline tests plus the ZIP package tests) |
| `e2e` | builds the ZIP, unzips it, then `e2e/validate_e2e_uav_app.sh` against the unzipped tree: `make init`, build, deploy, run a pipeline, and check, in a real browser (Playwright), that the camera plays on the ground-station dashboard (`E2E_DASHBOARD_STREAM=require`) |
| `gate` | always runs; fails unless the two jobs above passed (passes when no UAV file changed) |

On a PR the journey uses the package built from the PR (`fedaero-latest` is the last build of `main`, so it cannot contain the PR).
Every night, and on demand (`workflow_dispatch`, package=published), the same journey runs on `fedaero-latest`, downloaded with the
guides' `curl -OjL`, to catch a broken release.

Mark **`UAV tests / gate`** as a required status check for `main` (Settings > Branches). Do not require
`pr-suite` or `e2e` directly: they are skipped when a PR touches no UAV file, and a skipped required check blocks the merge.

Script knobs for CI: `E2E_APP_ROOT` (tree to test, e.g. the unzipped ZIP), `E2E_PYTHON` (a Python with Playwright, see requirements-e2e.txt),
`E2E_DASHBOARD_STREAM=require|try|skip`, `DET_DEVICE_CHOICE`, `CAPTIONING_CHOICE`, `GROUND_STATION_CHOICE`.

## Report

Every run writes `reports/<tiers>-<date-time>/` (and `reports/latest`):

| File | Content |
| --- | --- |
| `report.html` | totals, per-tier table, environment, every test with status, tier, duration, reason or failure text; filter by status |
| `report.md` | the same, short, for a pull request or a chat |
| `report.json` | every test as a record, for tools |
| `junit.xml` | for CI |

The environment block names the tree under test, commit, command, capabilities (GPU, NPU, camera, Docker) and
the DL Streamer Pipeline Server image. `--no-report` turns it off, `--report-dir DIR` chooses the folder.

## Layout

| Folder | Tier | Answers |
| --- | --- | --- |
| `static/` | files only | Do compose files, ports, nginx, pipelines, Makefiles and tags agree with each other and with DLSPS rc3? |
| `docs/` | guides against code | Do links, make targets, file names, snippets, REST examples, ports and tags in the guides exist and work? |
| `skills/` | agent skills | Do skills, their evals and the skills-validation script say what the code does? |
| `unit/va`, `unit/gs` | code with fakes | Camera file parser, request builder, pipeline manager, overlay; ground-station backend (fake pipeline server and relay) |
| `live/` | running stacks | Does the deployed application work, and reject bad input? |
| `customize/` | guides, extra | Do the documented customizations produce working requests and results? |
| `e2e/` | the validation script | Does a fresh deployment pass `validate_e2e_uav_app.sh`? |
| `package/` | ZIP of the guides | Does `uav-mission-apps.zip` unzip to `uav-vision-analytics` + `uav-ground-station`, without `tests/`, secrets or build output, and does `make init` work there? Is the release URL reachable? |
| `lib/` | helpers | repo paths, loaders, fake servers, stack client, report plugin |

Test files have unique names (no `__init__.py`), so a failing id points at one file.

[TEST_PLAN.md](TEST_PLAN.md) has the plan: which tier runs when, the scenario catalog and the known findings.
