# Using the assistant

The UI is built for a landscape touch screen: large targets, no hover-only actions. The
navigation rail is on the left. **EN/PL** in the header switches the UI language.

## Ask

1. Type a question, for example "How do I tie down a small aircraft outdoors?", and tap **Ask**.
2. The answer streams in. It is then shown as numbered steps. Warnings and cautions from the
   manual are highlighted.
3. Every step has one or more citation chips (`S1 · manual p. 29 (1-8)`). The first number is
   the PDF page; the value in brackets is the page label printed in the manual.
4. Tap a chip to open the manual at that page (read-only viewer; next/previous page, zoom). The
   passage the answer used is shown below the page.

If the manuals do not contain the answer, the assistant says **"Not found in the loaded
manuals"** and lists the closest pages instead of guessing. The threshold is `MIN_RELEVANCE` in
Settings.

The **metrics panel** on the right shows live CPU, GPU, NPU and memory values from
metrics-manager, and the speed of the last answer: time to first token, tokens/s, token count,
total time. Values the device does not report show "n/a" with the reason. The device that runs
the current stage (from Settings) is highlighted.

## Library

- **Add documents** or drop files: PDF, DOCX, TXT. Each file shows its own progress: queued →
  checking → indexing (with an estimate) → ready, or the reason it was rejected.
- Limits are shown above the list (see [limits.md](limits.md)).
- **View** opens a PDF; **Delete** removes a document from the index and the device; **Delete
  all documents** purges the library.
- Indexing a large manual takes minutes (faster with the embedding on the NPU), and questions
  wait until it is finished (chatqna-core embeds and answers in the same process).

## Settings

- **Pipeline**: for each stage (answer model, embedding, reranker) pick the model and the device
  (CPU, GPU or NPU). By default the answer model runs on the GPU and the embedding and reranker on
  the NPU; `make prereq` falls back to the GPU or CPU when a device is not present. Each model
  shows a card: parameters, use, backend, supported devices, license. A note under a device
  button shows "not present" (the device is missing), "not installed" (the model files for it
  are missing, for example the NPU export of an LLM) or the placement status (validated, not yet
  verified, not supported). Devices that can't be used are disabled. With
  the answer model on the NPU, the prompt is capped and questions wait for each other (see
  [limits.md](limits.md)).
- **Limits** and `MIN_RELEVANCE`.
- **Apply**. Changes to models, devices, language or max tokens restart chatqna-core. A change of
  embedding model also re-indexes every document. The header shows the progress: validating →
  writing config → restarting → loading models → re-indexing → ready. The time to ready is kept
  in the history. If the new configuration fails, the previous one is restored.

## Benchmark

Compares models and devices on this device. Pick the models and devices to sweep for each stage
and a preset (**Quick** or **Standard**), then start the run. Each job restarts chatqna-core with
one placement, indexes a fixed 12-page corpus and asks fixed questions. Settings are locked
while the run is in progress, and your settings and library are restored at the end. The results
show load time, indexing rate, time to first token, decode rate, latency, utilization, power and
memory, and can be downloaded as CSV, HTML or PDF. See [benchmarks.md](benchmarks.md).

## Prerequisites

The same checks as `make check` (device, drivers, Docker, images, models and their revisions),
plus live checks (chatqna-core, the restart path, metrics series). Each problem has a fix hint.
**Re-run checks** refreshes the live part; run `make check` on the device to refresh the host part.

## Architecture

A static view of the running stack, generated from the compose file and the current settings:
diagram, components (business logic, OEP services, supporting services), APIs and whether they
are standard, models with their devices, and data stores.

## Demo

Shown after `make demo-prereq`. **Load C-S** loads one FAA handbook (677 pages, a few minutes
on CPU); **Load C-M** loads three (~2,200 pages). The scripted questions open the Ask page with
the question filled in. The handbooks are U.S. Government works (public domain).
