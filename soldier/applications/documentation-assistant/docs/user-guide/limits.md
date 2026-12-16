<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Review the upload limits, rejection codes, and known limitations of the Handheld User Documentation Assistant, including indexing time, retrieval depth, latency, and NPU constraints.
   :keywords: limits, upload limits, known limitations, rejection codes, indexing time, latency, NPU, citations
```
hide_directive-->

# Limits and Known Limitations

## Upload Limits

The defaults below can be changed on the **Settings** page.

| Limit | Default | Response when exceeded |
| --- | --- | --- |
| File size | 250 MB | `file_too_large` (the web server also rejects bodies over 260 MB) |
| Pages per document | 1,200 | `too_many_pages` |
| Documents | 25 | `too_many_documents` |
| Pages in the library | derived from device memory | `corpus_too_large` |
| Files per upload | 10 | `too_many_files` |

Files are also rejected when:

| Code | Reason |
| --- | --- |
| `unsupported_format` | Not PDF, DOCX, or TXT |
| `type_mismatch` | The extension does not match the content |
| `encrypted_pdf` | The PDF is password protected |
| `corrupt_file` | The file cannot be read |
| `no_text_layer` | Scanned PDF without text (OCR is not supported) |
| `empty_document` | No text at all |
| `duplicate` | The same file (sha256) is already in the library |

Every size or count rejection names the limit and its current value.

## Known Limitations

- **Text only.** Figures and diagrams are not extracted or returned. Citations are page-level;
  the page viewer shows the figures on the cited page.
- **Answers wait for indexing.** Chat Q&A Core indexes and answers in one process. While a large
  manual is being indexed, questions wait; the Ask page shows the document and an estimate.
- **Indexing time.** Indexing 677 pages takes about 2 minutes with the embedding on the NPU of an
  Intel® Core™ Ultra 7 356H, and about 7.5 minutes on its CPU. The index is kept on disk. The
  library is re-indexed only after a change of embedding model or embedding settings, or after
  a start in ephemeral mode.
- **Retrieval depth.** The three best chunks after reranking go to the model, so an answer cites
  at most three passages.
- **Not every line has a page reference.** Small models leave about 1 step in 10 without a
  citation. The Ask page then says "Some lines have no page reference; check the sources". The
  Backend never invents a citation.
- **Out-of-corpus refusals take as long as an answer.** The relevance score is available only
  after generation.
- **Token counts** in the metrics panel come from running the model tokenizer on the streamed
  text. They can differ slightly from the server-side count.
- **Latency.** On an Intel® Core™ Ultra 7 356H, Gemma 4 E2B (INT4) gives the first token in about
  1.4 s on the GPU and on the NPU, and Phi-3.5-mini (INT8) in about 1.5 s on the GPU and 3 s on
  the NPU. These figures include retrieval and reranking, with the top 3 chunks and prompts of
  about 1,000 tokens. On a 22-core Intel® Xeon® CPU, Phi-3.5-mini (INT8) takes about 8 s to the
  first token and runs at about 9 tokens/s. Measure your device with the Benchmark page or
  `make benchmark` (see [Benchmarks and Evaluation](./benchmarks.md)).
- **LLM on the NPU.** The NPU runs an INT4 channel-wise export:
  - The prompt is capped at 4,096 tokens. The lowest-ranked context chunks are dropped to fit.
  - Answer quality is lower than on the GPU or CPU. Gemma 4 E2B answers are correct but shorter
    (fewer steps). Above about 2,000 prompt tokens, the model loses facts and garbles numbers.
    Phi-3.5-mini also garbles spans in long prompts. Check the cited pages.
  - The 7B models (`Intel/neural-chat-7b-v3-3`, `mistralai/Mistral-7B-Instruct-v0.3`) need more
    memory on the NPU; use them on devices with 32 GB.
- **One NPU job at a time.** Chat Q&A Core runs NPU jobs one after the other. With the LLM on the
  NPU, retrieval for another question waits until the current answer is finished.
- **Placements.** Every model and device placement has the status `expected`. Validation on a
  target device promotes it to `validated` (see [Models](./models.md)).
- **Power, frequency, and temperature** show "n/a" in VMs and on hosts without RAPL or hwmon
  access.
