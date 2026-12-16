<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Developer Guide

## UI Development Without ROS

Run the headless API and web that can be accessed by a browser:

```bash
make start-dev-api
```

The command will install required packages, start API server and display link to open in a web browser.
Saved-scene edits, settings, maps, Scenescape login/pairing, and REST/MQTT
operations use the existing backend and normal
`~/.local/share/scenescape-handheld/` data store.

This local development server does not support ROS, SLAM, live mapping, detection, or voice control.

By default API listens only on localhost on a random port. Edit `BIND_HOST`, `HTTP_PORT` in [api_server.py](../../handheld/ui/api_server.py) to set desired values.

## Tests

**Unit tests** cover application logic, Qt components, native-library behavior
such as mesh processing and AprilTag detection, and Linux process and
installer-script behavior. The installer tests do not perform an actual
installation. ROS and external services are mocked where needed.

```bash
make test-unit
make test-unit-light
```

The `test-unit` target checks and installs the dependencies from
`requirements-test.txt` on each run and uses `QT_QPA_PLATFORM=offscreen`.
It also runs Node.js tests using runtime under `.tools`

The `test-unit-light` target runs only the python tests using a separate `.venv-test-light`
environment with only pytest, NumPy and requests, from
`requirements-test-light.txt`. Tests needing optional libraries are skipped;
the target displays the reasons.

Use `make test-unit` for full coverage.

## Quality Tool Make Targets

Use following targets for source code formatting, linting, Software Composition Analysis (SCA) and Static Application Security Testing (SAST)

| Target                                                           | Purpose                                                             |
| ---------------------------------------------------------------- | ------------------------------------------------------------------- |
| `make lint`                                                      | Run Ruff and Markdownlint.                                          |
| `make fix-linter`                                                | Apply Ruff's safe automatic fixes; it does not reformat files.      |
| `make format`                                                    | Format supported Python, web, docs, shell, YAML, and XML sources.   |
| `make format-check`                                              | Check formatting without modifying files.                           |
| `make sast`                                                      | Run Bandit, ShellCheck, Gitleaks, and CodeQL.                       |
| `make bandit`, `make shellcheck`, `make gitleaks`, `make codeql` | Run one SAST scanner.                                               |
| `make sca`                                                       | Run pip-audit and Trivy.                                            |
| `make pip-audit`, `make trivy`                                   | Run one SCA scanner.                                                |
| `make sdl`                                                       | Run both `sast` and `sca`.                                          |
| `make clean`                                                     | Remove generated `build/sast` reports and `build/codeql` databases. |

## Understanding Failures

A nonzero exit from `make sast`, `make sca`, or `make sdl` means at least one
scanner failed its configured gate or could not complete. These aggregate
targets continue running their remaining scanners, then return nonzero if any
scanner failed. A failure is a request to inspect the console output and
reports, not by itself proof that the application is broken or that every
finding is exploitable.

Reports are written under `build/sast/`:

| Scanner    | Reports                                                                       |
| ---------- | ----------------------------------------------------------------------------- |
| Bandit     | `bandit.json`                                                                 |
| CodeQL     | `codeql-<language>.sarif`, `codeql-<language>.html`                           |
| Gitleaks   | `gitleaks.sarif`, `gitleaks.html`                                             |
| pip-audit  | Findings are printed to the terminal; no report file is currently configured. |
| ShellCheck | `shellcheck.json`, `shellcheck.html`                                          |
| Trivy      | `trivy.sarif`, `trivy.html`                                                   |

For CodeQL, only SARIF `error` findings fail the findings gate; `warning` and
`note` results do not. Database creation, analysis, or report-generation errors
still fail the target. For other scanners, inspect each tool's output and the
configured severity thresholds before deciding on remediation or an accepted
exception.

`make clean` removes generated reports and CodeQL databases. It does not remove
the cached local tools in `.tools/` or `.venv-dev`.
