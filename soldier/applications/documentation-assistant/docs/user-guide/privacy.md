<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Review what the Handheld User Documentation Assistant stores and where, how ephemeral mode works, and which network and web security settings apply.
   :keywords: privacy, data handling, stored data, ephemeral mode, network, web security, models
```
hide_directive-->

# Privacy and Data Handling

## What Is Stored, and Where

| Data | Location | Removed by |
| --- | --- | --- |
| Uploaded originals | `data/app/originals/<doc id>/` | Delete / Delete all, `make clean` |
| Library database (document names, sizes, pages, states, settings) | `data/app/app.sqlite3` | Delete all (documents), `make clean` |
| Search index (chunk vectors and text) | `data/chatqna/index/` (memory only in ephemeral mode) | Delete / Delete all, `make clean` |
| Models | `data/chatqna/model_cache/` | `make clean` |
| Metrics (numbers, series names, model and device IDs) | `data/metrics/metrics.jsonl` (rotated at 50 MB, 2 archives) | `make clean` |
| Benchmark reports (IDs, page numbers, timings) | `reports/` | `make clean` |

Not stored: questions, answers, or chat history. Logs contain IDs, counts, and timings, never
question or document text. Metrics carry only numbers and IDs.

## Ephemeral Mode

`make run EPHEMERAL=1` keeps the originals and the database on a RAM disk (2 GiB), and the search
index in memory. Nothing about the documents is written to disk, and `make stop` wipes them. The
header shows the mode. Models and metrics stay on disk.

## Network

- Only the web server port is published (`127.0.0.1:8090` by default). All
  other services are on internal Docker networks without internet access. Only the web server
  and Backend network can route out, and nothing there initiates outbound connections.
- At runtime the models load in offline mode (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`); no
  token is stored.
- `make prereq` and `make demo-prereq` are the only commands that use the network.
- `scripts/offline-capture.sh [seconds]` records any connection from the application containers
  to anything outside the compose networks. Run it during `make run` and a demo
  session with the network disconnected; the expected result is 0.

## Web Security

Strict Content-Security-Policy (no inline or remote scripts), HTTP Strict Transport Security
(HSTS), `X-Frame-Options: DENY`,
no referrer. The PDF viewer uses the `pdf.js` core only: no scripting, no XFA forms, read-only.
Settings can restart Chat Q&A Core through a socket proxy that allows exactly two Docker API
calls (inspect and restart of that one container) and rejects everything else.

## Models

Only models approved in the model provenance review are allowed (`config/models.yaml`, see
[Models](./models.md)). `make prereq` and `make check` fail if a model that is not in the
allowlist is found in the model cache or the configuration, or if the image contains model files.
