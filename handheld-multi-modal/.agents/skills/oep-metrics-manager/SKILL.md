---
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
name: oep-metrics-manager
description: Use when reading Handheld hardware telemetry or troubleshooting optional Prometheus inference metrics from Chat Q&A, Audio Analyzer and Text To Speech.
---

# Metrics Manager

Published container image `intel/metrics-manager` (tag pinned in `compose/handheld-multi-modal.yaml`),
source `edge-ai-libraries/microservices/metrics-manager/`. Compose service
`metrics`; host ports `127.0.0.1:9090` (API), `9273` (Prometheus export) and
`8186` (custom metrics input).

## Deployment

- `privileged`, `pid: host`, `apparmor:unconfined`, `/sys` and `/run`
  read-only, `/dev/dri` and the render group are the upstream service's own
  requirements for host sysfs telemetry.
- `config/metrics/telegraf.conf` adds a `[[inputs.docker]]` block that reads
  `/var/run/docker.sock` (read-only) for per-container CPU and memory of
  running `handheld-*` containers.
- Data flows **Metrics Manager → Backend → UI**
  (`backend/app/telemetry.py`). Do not wire the browser to host telemetry or
  build a separate aggregator.

## API

- `GET :9090/health` is liveness only.
- `GET :9090/api/v1/metrics/latest` mixes second and nanosecond timestamps
  from different sources; normalize per series.
- `GET :9090/metrics/stream` with `Accept: text/event-stream`: samples have
  `name`, `labels`, `value` and `timestamp` (epoch ms).
- `GET :9273/metrics`: Prometheus text export.

## Metrics

- CPU: `cpu_usage_user`, `cpu_usage_system`, `cpu_usage_idle` (%, aggregate).
  `cpu_frequency_avg_frequency_hz` is Hz (displayed as MHz).
- Memory: `mem_used_percent`, `mem_available_percent` (%), `mem_total`,
  `mem_used` (bytes). CPU package temperature: `temp_temp` (°C).
- GPU: `gpu_engine_usage_usage` (%) labelled by engine;
  `gpu_frequency_cur_freq_hz{type="cur_freq"}` (Hz, displayed as MHz);
  `gpu_power_power_w{type="gpu_cur_power"}` (W).
  There is no GPU memory utilization series and no `gpu_usage_percent`.
- NPU: `npu_utilization` (%), `npu_power_w` (W), `npu_temperature_c` (°C),
  `npu_frequency_hz` (Hz), `npu_bandwidth_bytes_per_second` (bytes/s), and
  `npu_memory_bytes` (displayed as MiB; negative readings are unavailable).
  Utilization can read 0 when the driver does not expose NPU busy time.
- Package power: `powerstat_package_current_power_consumption_watts{package_id="0"}`
  (W), with `rapl_power_power_w{domain="package-0"}` when `ENABLE_RAPL=true`
  as an alternative.
  These measure the same package domain; the Backend selects one, never their sum.
- Containers: `docker_container_cpu_usage_percent{cpu="cpu-total"}` (100 =
  one core), `docker_container_mem_usage`, `docker_container_mem_limit`
  (bytes), `docker_container_mem_usage_percent`, and `docker_n_cpus`, which
  the Backend divides by to show a share of the whole machine.
- Package power is not CPU-only or total-system power. Do not add overlapping
  GPU, package and NPU power domains.
- Keep missing, stale, unsupported, sentinel and real-zero values distinct;
  never synthesize a value.

## Per-service series (not served by the pinned images yet)

Metrics-enabled builds expose these series directly. The current pinned images
do not export them, so the Handheld reports them as `missing`. Metrics Manager
pulls from the service endpoints; none of the inference services call it or
wait for it. Check service health and inference separately from a scrape failure.
The name mapping is `SERVICE_METRICS` in `backend/app/telemetry.py`.

To check the exporters from the Handheld host, run a successful request against
the relevant service first (stream Chat Q&A for token timings), then scrape its
loopback port directly:

```sh
curl --noproxy '*' -fsS http://127.0.0.1:8888/metrics  # Chat Q&A, no gateway prefix
curl --noproxy '*' -fsS http://127.0.0.1:8011/metrics  # Audio Analyzer
curl --noproxy '*' -fsS http://127.0.0.1:8012/metrics  # Text To Speech
```

Look for the families below, not just HTTP 200. If a direct scrape works but
the Handheld shows `missing`, check the collector's `/api/v1/metrics/latest`
and then the Backend's `/api/metrics` (`data.services`). Do not treat missing
series as zero.

- Chat: `chatqna_ttft_seconds`, `chatqna_queue_wait_seconds`,
  `chatqna_decode_tokens_per_second`, `chatqna_request_seconds` (histograms),
  `chatqna_requests_total{outcome}`, `chatqna_requests_in_flight`.
- ASR: `audio_analyzer_inference_seconds` (key `model_seconds`),
  `audio_analyzer_audio_duration_seconds` (histograms; `rtfx` is derived from
  the two), `audio_analyzer_requests_total{outcome}`,
  `audio_analyzer_requests_in_flight`.
- TTS: `tts_time_to_first_audio_seconds`, `tts_rtf`, `tts_generate_seconds`
  (histograms), `tts_requests_total{outcome}`, `tts_requests_in_flight`.

Shape seen by the Backend: every series is `{name, tags{host,...}, fields{value},
timestamp}`; types are lost. A Prometheus-scraped histogram arrives as flat
`<name>_bucket{le}`, `_sum` and `_count` series, so percentile bucket bounds
can be read from the cumulative counts, with p95 withheld below 20 samples.
The Panel uses means, not bucket bounds. An OTLP push
keeps only `_count`, `_sum`, `_avg`, `_min`, `_max` (no buckets), so p50/p95 stay
null. Series stay on `:9273` up to 60 s after the last write with their original
timestamp, which is how stale is told from fresh.

The `[[inputs.prometheus]]` example in `config/metrics/telegraf.conf` is
disabled for stock images. To test metrics-enabled development images, use a
local Compose override to mount a Telegraf config with the block enabled at
`/etc/telegraf/telegraf.conf`; leave the stock config unchanged. The block uses
the internal addresses `chatqna:8888`, `audio-analyzer:8010`, and `tts:8011`,
with a `namepass` allowlist. It must keep
`metric_version = 1`: version 2 makes a scraped histogram emit a duplicate `le`
label, `/api/v1/metrics/latest` returns HTTP 500 and all telemetry stops.

Snapshot: the telemetry data (`data` from `GET /api/metrics`, or the SSE
`telemetry` event payload) carries `services`: `{chat, asr, tts}`, each
`{state, metrics{key: {value, unit, state, p50, p95, count}}}` with
`state` of `ok`, `stale` or `missing`. Every key is always present; absent
series are `missing` with `value` null, and a real 0 stays 0. The Backend only
reads and relays these series: no outcome counting, no queue or in-flight
counters, no histograms, no targets or pass/fail. Separately, the collector in
`backend/app/performance.py` records successful end-to-end durations it observes
(`kpis.services`, `source: "handheld"`, includes queue wait). Those are always the
service tile headline; these `services` series only add a "Reported by … (since it
started)" line to Details, and exact decode tokens/s replaces the approximate
words/s on the Answer speed tile.

Check that host and container series are fresh:

```sh
curl -fsS http://127.0.0.1:9273/metrics \
  | grep -E '^(cpu_usage_idle|mem_used_percent|docker_container_cpu_usage_percent)'
```
