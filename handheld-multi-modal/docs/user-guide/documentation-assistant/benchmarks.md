<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Measure the performance and answer quality of the Handheld User Documentation Assistant with the Benchmark page and the make benchmark command, and review the metrics, targets, and ground-truth questions.
   :keywords: benchmark, make benchmark, Metrics Manager, TTFT, TPOT, latency, answer quality, ground-truth questions, MIN_RELEVANCE, offline check
```
hide_directive-->

# Benchmarks and Evaluation

The assistant provides two ways to measure performance and answer quality:

| Tool | Where | Measures |
| --- | --- | --- |
| **Benchmark page** | In the application | Model × device sweeps. Each job restarts Chat Q&A Core with one placement, indexes a fixed 12-page corpus, and replays fixed questions. The results can be exported as CSV or HTML. |
| **`make benchmark`** | On the device | Platform metrics windows, `docker stats` samples, a hardware report, and an answer-quality evaluation on the ground-truth questions against the loaded library. |

Both tools use the single Metrics Manager instance as their only collector. Numbers measured on
one device apply only to that device. Every report records the hardware, the models, and the
devices used.

## Benchmark Page

1. Open **Benchmark** and select the models and devices to sweep for each stage.
2. Pick a preset:
   - **Quick**: no warm-up, one repetition;
   - **Standard**: one warm-up, three repetitions.
3. Start the run. Settings are locked while it runs. At the end, the saved settings and the
   library are restored and any missing documents are re-indexed.

Each row of the result reports:

- model load time;
- indexing time and rate;
- time to first token (TTFT) and end-to-end latency at p50 and p95;
- time per output token (TPOT) and decode rate;
- answer length;
- average CPU, GPU, and NPU utilization, power, and peak memory, sampled at 1 Hz.

TTFT includes query embedding, retrieval, reranking, and LLM prefill.

## `make benchmark`

```bash
make demo-prereq          # once; then load the demo handbooks on the Demo page
make benchmark            # scenarios "idle ask"
make benchmark SCENARIOS=ask BENCH_LIMIT=10 BENCH_INTERVAL=10
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `SCENARIOS` | `idle ask` | `idle`: application running, models loaded, no requests. `ask`: ground-truth questions through `/api/v1/ask` |
| `BENCH_IDLE_S` | `60` | Length of the idle window in seconds |
| `BENCH_LANG` | `en` | Question languages; `en,pl` adds the cross-lingual set |
| `BENCH_LIMIT` | all | Maximum number of questions |
| `BENCH_INTERVAL` | `0` | Pause between questions in seconds |

For each scenario, the script empties the Metrics Manager JSONL, runs the load and copies the
JSONL into the run directory, sampling `docker stats` meanwhile. The output goes to
`reports/<UTC timestamp>/`:

| File | Content |
| --- | --- |
| `report.md` | Setup, answer-quality and latency metrics, `MIN_RELEVANCE` calibration, per-question results, platform metrics per scenario, per-container CPU and memory |
| `ask/answers.jsonl` | One record per question: IDs, gold pages, retrieved and cited pages, timings. No question or answer text |
| `<scenario>/metrics.jsonl` | Platform series and application KPIs for the window |
| `<scenario>/docker-stats.jsonl` | Container CPU and memory, 5 s samples |
| `hardware_report.log` | Output of `tools/hardware_report.sh`: CPU, memory, kernel, BIOS, drivers, NPU firmware, power profile |

`tools/hardware_report.sh` reads some values with `sudo turbostat`, so it may ask for your
password.

### Metrics and Targets

| Metric | Definition | Target |
| --- | --- | --- |
| Page hit@k | Share of in-corpus questions with at least one gold page among the reranked sources | ≥ 0.85 (English) |
| MRR@k | Mean of 1 / rank of the first gold page among the reranked sources; 0 if absent | ≥ 0.70 |
| Time to first token | From the `/ask` request to the first answer token, including retrieval and reranking; p50 and p95 | GPU, INT4 3–4B: p50 ≤ 2 s; NPU: p50 ≤ 4 s |
| Decode rate | 1 ÷ TPOT, where TPOT = (t_last − t_first) ÷ (output tokens − 1) | GPU ≥ 16 tokens/s; NPU ≥ 10 tokens/s |
| End-to-end latency | From the request to the last token; p50 and p95 | p50 ≤ 18 s on the GPU |
| Page-level citation precision | Citations on a gold page ÷ all citations, for grounded answers | ≥ 0.90 |
| Citation recall | Gold pages cited ÷ gold pages | ≥ 0.70 |
| Out-of-corpus refusal | Correct "not found" answers ÷ out-of-corpus questions | ≥ 0.90 |
| False refusal | "Not found" answers ÷ in-corpus questions | ≤ 0.05 |
| Steps without a citation | Answer steps with no valid source label | 0 |

The targets apply to INT4 LLMs on the GPU or NPU. On the CPU, and for INT8 LLMs, the values are
recorded without a pass/fail check.

The **`MIN_RELEVANCE` calibration** table shows the share of questions that each threshold would
refuse. Use it to choose the value in Settings: the lowest value that still refuses the
out-of-corpus questions.

### Charts From the Metrics JSONL

The copied JSONL files can be turned into CSV files and charts:

```bash
make bench-venv           # once, needs the network: .venv with tools/requirements.txt
.venv/bin/python tools/extract-metrics.py reports/<ts>/ask/metrics.jsonl --output-dir reports/<ts>/ask/extracted
.venv/bin/python tools/visualize-metrics.py reports/<ts>/ask/extracted
```

## Ground-Truth Questions

The question sets are `eval/questions.jsonl` (benchmark and `make benchmark`) and
`eval/demo-questions.jsonl` (scripted questions on the Demo page). They contain one JSON object
per line, with questions and page numbers only, never document text.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | string | Unique ID |
| `question` | string | Question text |
| `lang` | `en` \| `pl` | Question language |
| `corpus` | `C-S` \| `C-M` \| `C-L` | Demo corpus the question belongs to |
| `gold_doc` | string \| null | File name from `config/demo/manifest.yaml`; `null` for out-of-corpus questions |
| `gold_pages` | int[] | 1-based PDF page numbers, sorted and unique; empty for out-of-corpus questions |
| `gold_figures` | string[] | Figure IDs; required for `figure` questions |
| `answer_type` | `sop` \| `fact` \| `figure` \| `out_of_corpus` | Question type |
| `reference_answer` | string \| null | Short reference answer |
| `review` | `draft` \| `reviewed` \| `signed_off` | Review state |

Validate the files with:

```bash
python3 tools/validate_eval.py eval/questions.jsonl eval/demo-questions.jsonl [--pdf-dir data/demo]
```

`--pdf-dir` also checks that every gold page exists in the downloaded handbooks. `make test` runs
the check without it.

## Offline Check

`scripts/offline-capture.sh [seconds]` records every connection from the application containers to
anything outside the compose networks. Run it during `make run` and a demo session with the
network disconnected. The expected result is 0 connections.
