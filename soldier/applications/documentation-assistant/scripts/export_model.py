# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Exports an approved LLM to OpenVINO IR with NNCF weight compression, or an embedding
model that the chatqna image's transformers cannot load (`export: {kind: embedding}`).

The stock chatqna-core converter always exports LLMs as INT8. Models in config/models.yaml
that carry an `export:` block are exported by this tool instead, into the same cache layout
(<cache>/<model id>/openvino_model.xml + tokenizer), so chatqna-core loads them unchanged and
skips its own conversion. Runs offline; inputs come from the seeded cache or the scratch dir.

Subcommands:
  text-only   multimodal HF snapshot (e.g. Gemma 4) -> text-only HF checkpoint
  export      HF text checkpoint -> OpenVINO IR, NNCF compress_weights, tokenizer, export.json
  embedding   multimodal embedding snapshot (EmbeddingGemma 2) -> text-only FP32 IR whose
              `last_hidden_state` is pooled by chatqna-core; checked against sentence-transformers
              (runs in the model-export image, not the chatqna image)

Example:
  python export_model.py text-only --src <snapshot dir> --out /tmp/export_scratch/google/gemma-4-E2B-it/hf
  python export_model.py export --src /tmp/export_scratch/google/gemma-4-E2B-it/hf \
      --out /tmp/model_cache/google/gemma-4-E2B-it --mode INT4_ASYM --group-size 128 --ratio 1.0 --greedy
  python export_model.py embedding --src <snapshot dir> --out /tmp/model_cache/google/embeddinggemma-2
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

HF_DIR = "hf"


def log(msg: str) -> None:
    print(f"[export] {msg}", flush=True)


def _fresh(path: Path) -> Path:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def _publish(tmp: Path, out: Path) -> None:
    """Swap the finished directory in, so a reader never sees a partial export."""
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)


def extract_text_model(src: Path, out: Path) -> None:
    """Keeps only the language model of a multimodal checkpoint (vision/audio towers dropped)."""
    # nosec B615 in this file: from_pretrained() reads local snapshots seeded at the approved revision.
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file
    from transformers import AutoConfig, AutoTokenizer, GenerationConfig

    config = AutoConfig.from_pretrained(src)  # nosec B615
    text_config = getattr(config, "text_config", None)
    if text_config is None:
        raise SystemExit(f"{src}: no text_config, not a multimodal checkpoint")
    prefix = "model.language_model."
    tensors: dict[str, torch.Tensor] = {}
    for shard in sorted(src.glob("*.safetensors")):
        with safe_open(str(shard), framework="pt") as f:
            for key in f.keys():
                if key.startswith(prefix):
                    tensors["model." + key[len(prefix) :]] = f.get_tensor(key)
    if not tensors:
        raise SystemExit(f"{src}: no {prefix}* tensors")
    tmp = _fresh(out.with_name(out.name + ".partial"))
    text_config.architectures = ["Gemma4ForCausalLM"] if text_config.model_type == "gemma4_text" else None
    text_config.torch_dtype = "bfloat16"
    text_config.save_pretrained(tmp)
    save_file(tensors, str(tmp / "model.safetensors"), metadata={"format": "pt"})
    GenerationConfig.from_pretrained(src).save_pretrained(tmp)  # nosec B615
    AutoTokenizer.from_pretrained(src).save_pretrained(tmp)  # nosec B615
    _publish(tmp, out)
    log(f"{src.name}: text-only checkpoint with {len(tensors)} tensors -> {out}")


def _patch_gemma4_text_export() -> None:
    """optimum-intel 2.3.0 only exports Gemma 4 as a VLM; its `gemma4_text` config cannot be
    traced (inherited Gemma 2 patcher). Reuse its Gemma 4 attention patch."""
    import types

    from optimum.exporters.openvino.model_configs import Gemma4TextOpenVINOConfig
    from optimum.exporters.openvino.model_patcher import Gemma2ModelPatcher, gemma4_text_attention_forward

    class Gemma4TextModelPatcher(Gemma2ModelPatcher):
        def __enter__(self):
            super().__enter__()
            for layer in self._model.model.layers:
                layer.self_attn._orig_forward = layer.self_attn.forward
                layer.self_attn.forward = types.MethodType(gemma4_text_attention_forward, layer.self_attn)

        def __exit__(self, exc_type, exc_value, traceback):
            super().__exit__(exc_type, exc_value, traceback)
            for layer in self._model.model.layers:
                layer.self_attn.forward = layer.self_attn._orig_forward

    Gemma4TextOpenVINOConfig.MAX_TRANSFORMERS_VERSION = None
    Gemma4TextOpenVINOConfig._MODEL_PATCHER = Gemma4TextModelPatcher


def export_ov(
    src: Path,
    out: Path,
    mode: str,
    group_size: int,
    ratio: float,
    manifest: dict,
    greedy: bool = False,
    detokenizer: bool = False,
) -> None:
    from importlib.metadata import version

    import nncf
    import openvino as ov
    from openvino_tokenizers import convert_tokenizer
    from optimum.intel import OVModelForCausalLM
    from transformers import AutoConfig, AutoTokenizer

    if AutoConfig.from_pretrained(src).model_type == "gemma4_text":  # nosec B615
        _patch_gemma4_text_export()

    t0 = time.monotonic()
    tmp = _fresh(out.with_name(out.name + ".partial"))
    # Same tokenizer artefacts as the stock OpenVINOBackend.convert_model().
    tokenizer = AutoTokenizer.from_pretrained(src)  # nosec B615
    tokenizer.save_pretrained(tmp)
    if detokenizer:
        # OpenVINO GenAI (the NPU LLM path) also needs the detokenizer.
        ov_tok, ov_detok = convert_tokenizer(tokenizer, add_special_tokens=False, with_detokenizer=True)
        ov.save_model(ov_detok, str(tmp / "openvino_detokenizer.xml"))
    else:
        ov_tok = convert_tokenizer(tokenizer, add_special_tokens=False)
    ov.save_model(ov_tok, str(tmp / "openvino_tokenizer.xml"))

    model = OVModelForCausalLM.from_pretrained(
        src, export=True, load_in_8bit=False, compile=False, trust_remote_code=False
    )
    log(
        f"{src}: exported to IR in {time.monotonic() - t0:.0f} s, "
        f"compressing ({mode}, group {group_size}, ratio {ratio})"
    )
    model.model = nncf.compress_weights(
        model.model, mode=nncf.CompressWeightsMode[mode], group_size=group_size, ratio=ratio
    )
    if greedy:
        # chatqna passes no sampling arguments, so generation_config.json decides.
        for key, value in {"do_sample": False, "temperature": None, "top_k": None, "top_p": None}.items():
            setattr(model.generation_config, key, value)
    model.save_pretrained(tmp)
    manifest = {
        **manifest,
        "greedy": greedy,
        "weight_compression": {"tool": "nncf.compress_weights", "mode": mode, "group_size": group_size, "ratio": ratio},
        "versions": {
            p: version(p) for p in ("openvino", "openvino-tokenizers", "nncf", "optimum-intel", "transformers")
        },
    }
    (tmp / "export.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if not (tmp / "openvino_model.xml").is_file():
        raise SystemExit(f"{src}: export produced no openvino_model.xml")
    _publish(tmp, out)
    log(f"{out.name}: done in {time.monotonic() - t0:.0f} s -> {out}")


# Mixed lengths so the check covers padding; prefixes are the model's query/document prompts.
PARITY_TEXTS = [
    "task: search result | query: How do I replace the hydraulic filter?",
    "title: none | text: Torque the retaining bolts to 25 Nm in a crosswise pattern, then re-check after "
    "the first engine run. Replace the O-ring whenever the cover is removed.",
    "title: none | text: Ostrzeżenie: odłącz zasilanie przed otwarciem obudowy.",
]
PARITY_MIN_COSINE = 0.999


def export_embedding(src: Path, out: Path, manifest: dict, max_length: int = 8192) -> None:
    from importlib.metadata import version

    import numpy as np
    import openvino as ov
    import torch
    from openvino_tokenizers import convert_tokenizer
    from sentence_transformers import SentenceTransformer
    from transformers import AutoModel, AutoTokenizer

    t0 = time.monotonic()
    tmp = _fresh(out.with_name(out.name + ".partial"))
    model = AutoModel.from_pretrained(
        src,
        vision_config=None,
        audio_config=None,
        dtype=torch.float32,  # nosec B615
        attn_implementation="eager",
    )
    text = model.language_model.eval()

    class LastHiddenState(torch.nn.Module):
        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def forward(self, input_ids, attention_mask):
            return self.inner(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state

    tokenizer = AutoTokenizer.from_pretrained(src)  # nosec B615
    tokenizer.model_max_length = max_length
    # Traced at another batch size and length than the parity batch, to exercise the dynamic shapes.
    trace = dict(tokenizer(PARITY_TEXTS[::2], padding=True, return_tensors="pt"))
    with torch.no_grad():
        ov_model = ov.convert_model(LastHiddenState(text), example_input=trace)
    for port, name in zip(ov_model.inputs, ("input_ids", "attention_mask"), strict=False):
        port.get_tensor().set_names({name})
    ov_model.outputs[0].get_tensor().set_names({"last_hidden_state"})
    ov_model.reshape({name: ov.PartialShape([-1, -1]) for name in ("input_ids", "attention_mask")})
    # The model card forbids fp16: keep FP32 weights.
    ov.save_model(ov_model, str(tmp / "openvino_model.xml"), compress_to_fp16=False)
    text.config.save_pretrained(tmp)
    tokenizer.save_pretrained(tmp)
    ov.save_model(convert_tokenizer(tokenizer, add_special_tokens=False), str(tmp / "openvino_tokenizer.xml"))
    log(f"{src}: exported to IR in {time.monotonic() - t0:.0f} s, checking parity")

    # Same pooling chatqna-core applies (mean over the attention mask, then L2 normalize).
    compiled = ov.Core().compile_model(tmp / "openvino_model.xml", "CPU", {"INFERENCE_PRECISION_HINT": "f32"})
    example = tokenizer(PARITY_TEXTS, padding=True, return_tensors="np")
    hidden = compiled({"input_ids": example["input_ids"], "attention_mask": example["attention_mask"]})[0]
    mask = example["attention_mask"][..., None].astype(np.float32)
    pooled = (hidden * mask).sum(1) / np.clip(mask.sum(1), 1e-9, None)
    ours = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
    del model, text
    reference = SentenceTransformer(
        str(src),
        device="cpu",
        model_kwargs={"dtype": torch.float32},
        config_kwargs={"vision_config": None, "audio_config": None},
    )
    ref = reference.encode(PARITY_TEXTS, normalize_embeddings=True, convert_to_numpy=True)
    cosine = (ours * ref).sum(1)
    if not np.isfinite(ours).all() or cosine.min() < PARITY_MIN_COSINE:
        raise SystemExit(f"{src}: OpenVINO embeddings differ from sentence-transformers (cosine {cosine.round(5)})")
    log(f"parity with sentence-transformers: min cosine {cosine.min():.6f}")

    manifest = {
        **manifest,
        "kind": "embedding",
        "output": {"name": "last_hidden_state", "dim": int(hidden.shape[-1]), "pooling": "mean", "normalize": True},
        "precision": "f32",
        "max_length": max_length,
        "parity": {"reference": "sentence-transformers", "min_cosine": round(float(cosine.min()), 6)},
        "versions": {
            p: version(p) for p in ("openvino", "openvino-tokenizers", "transformers", "torch", "sentence-transformers")
        },
    }
    (tmp / "export.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    _publish(tmp, out)
    log(f"{out.name}: done in {time.monotonic() - t0:.0f} s -> {out}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("text-only")
    p.add_argument("--src", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("export")
    p.add_argument("--src", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mode", default="INT4_ASYM")
    p.add_argument("--group-size", type=int, default=128)
    p.add_argument("--ratio", type=float, default=1.0)
    p.add_argument("--greedy", action="store_true", help="write a greedy generation_config.json")
    p.add_argument("--detokenizer", action="store_true", help="also write openvino_detokenizer.xml (NPU)")
    p = sub.add_parser("embedding")
    p.add_argument("--src", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model-id", default="")
    p.add_argument("--revision", default="")
    args = parser.parse_args()

    if args.cmd == "text-only":
        extract_text_model(args.src, args.out)
    elif args.cmd == "embedding":
        manifest = {"model_id": args.model_id, "revision": args.revision, "source": {"snapshot": args.src.name}}
        export_embedding(args.src, args.out, manifest)
    else:
        export_ov(
            args.src,
            args.out,
            args.mode,
            args.group_size,
            args.ratio,
            {"source": str(args.src)},
            args.greedy,
            args.detokenizer,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
