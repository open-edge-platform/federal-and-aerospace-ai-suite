# Benchmarks

This section explains how to measure the performance of the Handheld (Soldier System)
Blueprint. The blueprint offers two options, using the Edge Workloads and Benchmarks
approach and the Visual Pipeline and Platform Evaluation Tool (ViPPET).

The [Edge Workloads and Benchmarks Guide](./benchmarking/run-edge-benchmarks.md) describes
the platform-level benchmarking process: vision AI inference, hardware-accelerated media
processing, end-to-end video analytics pipelines, and generative AI.

The [ViPPET Guide](./benchmarking/run-vippet.md) describes how to configure and run AI video
pipelines on the device, and how to measure throughput, stream density, and hardware
utilization.

The Handheld Multi-Modal application itself also reports live CPU, memory, GPU, NPU, and power
telemetry in the **Resources** panel of the operator console. See the
[Operator Guide](./multi-modal/operator-guide.md#resources).

The **Performance** tab next to Resources shows time to alert, time to spoken answer, camera
frames per second, approximate answer speed, and peak memory over the last 5 minutes, plus one tile
each for Chat Q&A, Audio Analyzer, and Text To Speech. It describes the values without
grading them against targets. See the
[Operator Guide](./multi-modal/operator-guide.md#performance) for how to read the view.

<!--hide_directive
:::{toctree}
:hidden:

Edge Workloads and Benchmarks Guide <./benchmarking/run-edge-benchmarks.md>
ViPPET Guide <./benchmarking/run-vippet.md>
:::
hide_directive-->