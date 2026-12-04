# ViPPET Guide

The Visual Pipeline and Platform Evaluation Tool (ViPPET) benchmarks AI video pipelines on the
target device. It lets you configure workload parameters, run performance tests, and analyze
metrics such as throughput, CPU usage, and GPU usage, so you can compare how pipelines behave
across hardware targets, models, and input sources.

For the complete tool documentation, see the
[ViPPET user guide](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/visual-pipeline-and-platform-evaluation-tool/index.html). An indepth guide on performance
is available in the
[Performance README](https://github.com/open-edge-platform/edge-ai-libraries/tree/release-2026.3.0/tools/visual-pipeline-and-platform-evaluation-tool/vippet/tests/performance).

- **Predefined and custom pipelines** — Start from ready-to-use pipeline templates, or
  configure your own inputs, models, and execution paths.
- **Hardware metrics** — CPU frequency, GPU power usage, memory utilization, and other
  system metrics are available for analysis.
- **Built-in performance visibility** — Throughput, latency, and system utilization are
  collected in one place.

## Benchmarking Modes

| Mode | What It Does |
| ---- | ------------ |
| **Performance Testing** | Runs one or more pipelines with a fixed number of streams and measures throughput (FPS), system utilization, and optionally latency. |
| **Density Testing** | Finds the maximum number of concurrent streams that keep the per-stream FPS above a target floor. |
| **Benchmark Suites** | Runs prepared sets of performance tests of predefined pipelines, reporting FPS, resource usage, power, and end-to-end latency. |

A typical run has four steps: configure the pipelines and stream counts, start the job,
monitor the real-time system and pipeline metrics, and review the final FPS and output videos
when the job completes.

## Get Started

1. Check the
   [system requirements](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/visual-pipeline-and-platform-evaluation-tool/get-started/installation/system-requirements.html)
   and install ViPPET, following the
   [installation guide](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/visual-pipeline-and-platform-evaluation-tool/get-started/installation.html).
2. Run your first evaluation with the
   [quickstart guide](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/visual-pipeline-and-platform-evaluation-tool/get-started/quickstart.html).
3. Learn about the benchmarking modes in the
   [benchmarking guide](https://docs.openedgeplatform.intel.com/2026.3/edge-ai-libraries/visual-pipeline-and-platform-evaluation-tool/user-guide/benchmarking.html).

