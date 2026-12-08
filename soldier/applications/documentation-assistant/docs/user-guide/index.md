# Handheld User Documentation Assistant

An offline assistant for maintenance manuals on Intel® Core™ Ultra handheld devices. Upload PDF,
DOCX or TXT manuals and ask a question in plain language. The answer comes as numbered steps
with page citations, and a citation opens the manual at the cited page. Everything runs on the
device, and no data leaves it.

## Features

- **Grounded answers.** Numbered steps, each with a citation of the manual page that supports it.
  When the manuals do not contain the answer, the assistant says so and lists the closest pages.
- **Page viewer.** A citation opens the original PDF at that page, so the diagrams on the page
  are shown next to the answer.
- **Per-stage model and device choice.** For the LLM, the embedding and the reranker, you choose
  the model and the device: CPU, GPU or NPU.
- **Live metrics.** CPU, GPU, NPU, memory and power, plus the speed of the last answer.
- **Offline and private.** No outbound connections at runtime. There is no chat history, and no
  question or document text in logs or metrics. An optional ephemeral mode keeps the library in
  RAM only.

## Guides

| Guide | Content |
|---|---|
| [install.md](install.md) | Requirements, `make prereq`, first start, secure configuration, uninstall |
| [usage.md](usage.md) | Ask, Library, Settings, Benchmark, Prerequisites, Architecture, Demo, metrics panel |
| [architecture.md](architecture.md) | Components, question and ingestion pipelines, data stores, telemetry, security |
| [models.md](models.md) | Approved models, provenance rules, device placements, NPU constraints |
| [benchmarks.md](benchmarks.md) | Benchmark page, `make benchmark`, metrics and targets, ground-truth format |
| [limits.md](limits.md) | Upload limits and known limitations |
| [privacy.md](privacy.md) | What is stored where, ephemeral mode, network use |
| [troubleshooting.md](troubleshooting.md) | Common problems and fixes |
| [release-notes.md](release-notes.md) | Changes in each release |
