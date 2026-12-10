# Models

The assistant uses only the models listed in `config/models.yaml`, each pinned to a reviewed
Hugging Face revision. `make prereq` downloads them once, converts them to OpenVINO and writes
`data/chatqna/model_cache/models.lock.json`. At runtime the models load offline.

## Selection rules

1. **Provenance.** No model families trained in the PRC, and no derivatives of them. Examples:
   Qwen, DeepSeek, GLM, Yi, InternLM, MiniCPM, BAAI BGE, PaddleOCR. The rule covers every stage,
   including the models used to judge benchmark results. A model whose lineage cannot be
   documented is not used.
2. **OpenVINO support.** The model runs through optimum-intel or OpenVINO GenAI on the CPU, GPU
   or NPU.
3. **Fits on a handheld.** At most about 8B parameters. The default LLM uses INT4 weights.
4. **License.** The license must allow demonstration use and reuse.

`scripts/provenance-check.sh` runs in `make prereq` and `make check`. It fails if a blocked model
family appears in the model cache, the rendered chatqna-core configuration or the allowlist.

## Models used

| Model | Stage | Parameters | Publisher / lineage | License | Seeded by default |
|---|---|---|---|---|---|
| `google/gemma-4-E2B-it` | LLM (default) | 5.1B (2.3B effective) | Google DeepMind | Apache-2.0 | Yes |
| `microsoft/Phi-3.5-mini-instruct` | LLM | 3.8B | Microsoft | MIT | No |
| `Intel/neural-chat-7b-v3-3` | LLM (English) | 7B | Intel, Mistral-7B-v0.1 base | Apache-2.0 | No |
| `mistralai/Mistral-7B-Instruct-v0.3` | LLM (English) | 7B | Mistral AI | Apache-2.0 | No |
| `google/embeddinggemma-2` | Embedding (default) | 270M text path | Google DeepMind | Apache-2.0 | Yes |
| `ibm-granite/granite-embedding-125m-english` | Embedding (English) | 125M | IBM | Apache-2.0 | No |
| `cross-encoder/ms-marco-electra-base` | Reranker (English) | 110M | Google ELECTRA base, UKPLab/SBERT fine-tune | Apache-2.0 | Yes |

Seed the optional models with `make prereq EXTRA_MODELS=<id>,<id>`. They then become selectable
in Settings.

## How each model is prepared

| Model | Export (CPU, GPU) | NPU export |
|---|---|---|
| Gemma 4 E2B | `scripts/export_model.py`: text-only OpenVINO IR, NNCF INT4_ASYM, group size 128, greedy decoding | INT4_SYM channel-wise in `<model>/npu` |
| Phi-3.5-mini, neural-chat-7b, Mistral-7B | chatqna-core's optimum-intel export, INT8 | INT4 channel-wise in `<model>/npu`, created through chatqna-core |
| embeddinggemma-2 | Model-export image (`docker/model-export.Dockerfile`, no network): text-only FP32 IR. The export fails unless it matches sentence-transformers (cosine ≥ 0.999). | The same IR, compiled at [1, 512] |
| granite-embedding-125m, ms-marco-electra-base | chatqna-core's optimum-intel export, FP32 | The same IR, compiled at static shapes |

NPU exports are created only when `make prereq` finds an NPU.

embeddinggemma-2 runs with mean pooling, L2 normalization and the model's own prompts
(`task: search result | query: ` for questions, `title: none | text: ` for chunks). It runs at f32
on the CPU and GPU, because fp16 activations overflow. On the NPU it runs in fp16 and matches the
CPU f32 results (worst cosine 0.99999). The values come from the `embedding:` block in
`config/models.yaml`.


## NPU constraints

| Constraint | Effect |
|---|---|
| Static shapes | The LLM prompt is capped at 4,096 tokens; the lowest-ranked chunks are dropped to fit. Embedding chunks are cut at 512 tokens. |
| INT4 channel-wise LLM weights | Answers are shorter and lower in quality than on the GPU or CPU, especially for prompts above about 2,000 tokens. |
| One NPU job at a time, with a 5 ms gap | Retrieval for another question waits until the current answer is finished. This avoids NPU MMU translation faults. |
| embeddinggemma-2 at batch 1 | The NPU compiler gives wrong output at batch > 1 for this model. About 33 ms per chunk. |
| First compile | `make prereq` compiles the models for the configured devices. A model moved to the NPU later compiles on its first start there (about 65 s with every stage on the NPU, about 20 s on later starts). |

The chatqna image includes the NPU user-space driver (linux-npu-driver v1.39.1, level-zero
loader) and OpenVINO 2026.5.0.
