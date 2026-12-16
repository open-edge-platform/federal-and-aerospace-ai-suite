# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Seeds the chatqna-core model cache with the approved model revisions (make prereq).

Runs inside the derived chatqna image, online, once. Three steps:

  1. download   snapshot_download(repo, revision=<approved sha>) into /tmp/model_cache and
                point refs/main at that sha, so chatqna's own snapshot_download(repo)
                resolves to the reviewed revision when it later runs offline.
  2. convert    (subprocess, HF_HUB_OFFLINE=1) the stock chatqna converter
                OpenVINOBackend.convert_model(): tokenizer + OpenVINO IR, LLM as INT8; or, for
                a model with an `export:` block, export_model.py (NNCF weight compression).
                With --npu, each LLM whose NPU placement is not `unsupported` in xpu-matrix.yaml
                also gets an NPU export in <id>/npu: INT4 channel-wise IR plus the OpenVINO GenAI
                tokenizer and detokenizer, from chatqna-core's OpenVINOBackend.convert_npu_llm() or,
                for a model with an `export:` block, export_model.py (`npu_weight_compression`).
                Models with `export: {kind: embedding}` are skipped here: their transformers is
                newer than the chatqna image's.
  3. embedding  (--phase embedding, offline, in the model-export image) export_model.py
                embedding for the `export: {kind: embedding}` models.

Usage (see scripts/prereq.sh):
  python /opt/doc-assistant/seed_models.py --models-file /config/models.yaml [--extra id,id] [--npu]
  python /opt/doc-assistant/seed_models.py --phase embedding --models-file /config/models.yaml [--extra id,id]

Only models listed in models.yaml are accepted. No token is used or stored.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import yaml

# Paths inside the single-user prereq container (bind mounts / private tmpfs), not shared /tmp.
CACHE_DIR = Path("/tmp/model_cache")  # nosec B108
# Text-only intermediate checkpoints of exported models; removed after each export.
SCRATCH_DIR = Path("/tmp/export_scratch")  # nosec B108
# Never needed by the optimum export path; skipping them keeps the cache small and avoids
# pulling artefacts that were not part of the review (for example pre-converted ONNX/OV files).
IGNORE_PATTERNS = [
    "*.onnx",
    "*.onnx_data",
    "onnx/*",
    "openvino/*",
    "*.h5",
    "*.msgpack",
    "*.ot",
    "*.gguf",
    "flax_model*",
    "tf_model*",
    "rust_model*",
    "coreml/*",
    "*.tflite",
    "*.mlmodel",
    # mistral-inference duplicate of the sharded HF weights
    "consolidated.safetensors",
    "params.json",
]
STAGE_TO_TYPE = {"embedding": "embedding", "reranker": "reranker", "llm": "llm"}
NPU_DIR = "npu"
NPU_FILES = ("openvino_model.xml", "openvino_model.bin", "openvino_tokenizer.xml", "openvino_detokenizer.xml")


def log(msg: str) -> None:
    print(f"[seed] {msg}", flush=True)


def load_models(models_file: Path, extra: list[str]) -> list[dict]:
    """The `seed: default` models plus any extra allowlisted IDs."""
    models = yaml.safe_load(models_file.read_text(encoding="utf-8"))["models"]
    by_id = {m["id"]: m for m in models}
    unknown = [w for w in extra if w not in by_id]
    if unknown:
        raise SystemExit(f"not in the model allowlist (config/models.yaml): {', '.join(unknown)}")
    return [m for m in models if m.get("seed") == "default" or m["id"] in extra]


def repo_dir(model_id: str) -> Path:
    return CACHE_DIR / ("models--" + model_id.replace("/", "--"))


def is_embedding_export(m: dict) -> bool:
    return (m.get("export") or {}).get("kind") == "embedding"


def download(model: dict) -> None:
    from huggingface_hub import HfApi, snapshot_download

    model_id, revision = model["id"], model["revision"]
    info = HfApi().model_info(model_id, revision=revision)
    if info.sha != revision:
        raise SystemExit(f"{model_id}: hub returned revision {info.sha}, expected {revision}")
    files = [s.rfilename for s in info.siblings]
    ignore = list(IGNORE_PATTERNS)
    if any(f.endswith(".safetensors") for f in files):
        ignore += ["*.bin", "*.pt", "*.pth"]
    kept = [f for f in files if not any(fnmatch.fnmatch(f, p) for p in ignore)]
    log(f"{model_id}@{revision[:12]}: downloading {len(kept)} of {len(files)} files")
    path = snapshot_download(repo_id=model_id, revision=revision, cache_dir=str(CACHE_DIR), ignore_patterns=ignore)
    refs = repo_dir(model_id) / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    (refs / "main").write_text(revision)
    log(f"{model_id}: snapshot {path}")


def export(m: dict, target: Path, wc: dict, npu: bool = False) -> None:
    """Models with an `export:` block: text-only IR + NNCF weight compression (export_model.py)."""
    from huggingface_hub import snapshot_download

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import export_model  # noqa: E402

    hf = SCRATCH_DIR / m["id"] / export_model.HF_DIR
    snapshot = Path(snapshot_download(repo_id=m["id"], revision=m["revision"], cache_dir=str(CACHE_DIR)))
    if not (hf / "config.json").is_file():
        export_model.extract_text_model(snapshot, hf)
    manifest = {"model_id": m["id"], "revision": m["revision"], "source": {"snapshot": snapshot.name}}
    export_model.export_ov(
        hf,
        target,
        wc["mode"],
        int(wc["group_size"]),
        float(wc["ratio"]),
        manifest,
        bool(m["export"].get("greedy")),
        detokenizer=npu,
    )


def npu_llms(models_file: Path) -> set[str]:
    """LLM IDs whose NPU placement is not `unsupported` in xpu-matrix.yaml (next to models.yaml)."""
    matrix = yaml.safe_load((models_file.parent / "xpu-matrix.yaml").read_text(encoding="utf-8"))
    return {
        mid
        for mid, cells in matrix.get("models", {}).items()
        if cells.get("NPU", {}).get("status", "unsupported") != "unsupported"
    }


def convert(models: list[dict], npu_ids: set[str] = frozenset()) -> None:
    """Step 2 (offline): the stock chatqna-core conversion, plus the NPU LLM export with --npu."""
    sys.path.insert(0, "/my-app")
    from app.openvino_backend import OpenVINOBackend  # noqa: E402  (reads /tmp/model_config/config.yaml)

    backend = OpenVINOBackend()
    for m in models:
        target = CACHE_DIR / m["id"]
        if is_embedding_export(m):
            log(f"{m['id']}: exported by the model-export image (--phase embedding)")
            continue
        if (target / "openvino_model.xml").is_file():
            log(f"{m['id']}: already converted, skipping")
        else:
            if target.exists():
                # A previous conversion was interrupted: chatqna would skip a partial directory.
                shutil.rmtree(target)
            t0 = time.monotonic()
            if m.get("export"):
                log(f"{m['id']}: exporting ({m['export']['weight_compression']['mode']})")
                export(m, target, m["export"]["weight_compression"])
            else:
                log(f"{m['id']}: converting ({STAGE_TO_TYPE[m['stage']]})")
                backend.convert_model(m["id"], str(CACHE_DIR), STAGE_TO_TYPE[m["stage"]])
            if not (target / "openvino_model.xml").is_file():
                raise SystemExit(f"{m['id']}: conversion produced no openvino_model.xml")
            log(f"{m['id']}: converted in {time.monotonic() - t0:.0f} s")
        if m["stage"] == "llm" and m["id"] in npu_ids:
            convert_npu(backend, m, target / NPU_DIR)
        shutil.rmtree(SCRATCH_DIR / m["id"], ignore_errors=True)


def convert_npu(backend, m: dict, target: Path) -> None:
    model_id = m["id"]
    if all((target / f).is_file() for f in NPU_FILES):
        log(f"{model_id}: NPU export present, skipping")
        return
    # Export into a temporary directory and rename, so an interrupted run leaves no partial export.
    partial = target.with_name(target.name + ".partial")
    for path in (partial, target):
        if path.exists():
            shutil.rmtree(path)
    t0 = time.monotonic()
    log(f"{model_id}: exporting for NPU (INT4 channel-wise, OpenVINO GenAI)")
    if m.get("export"):
        # chatqna-core's convert_npu_llm() cannot export these either.
        export(m, partial, m["export"]["npu_weight_compression"], npu=True)
    else:
        backend.convert_npu_llm(model_id, str(partial))
    missing = [f for f in NPU_FILES if not (partial / f).is_file()]
    if missing:
        raise SystemExit(f"{model_id}: NPU export is missing {', '.join(missing)}")
    partial.rename(target)
    log(f"{model_id}: NPU export in {time.monotonic() - t0:.0f} s")


def export_embeddings(models: list[dict]) -> None:
    """Step 3 (offline, model-export image): the `export: {kind: embedding}` models."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import export_model  # noqa: E402

    for m in filter(is_embedding_export, models):
        target = CACHE_DIR / m["id"]
        if (target / "openvino_model.xml").is_file():
            log(f"{m['id']}: already exported, skipping")
            continue
        # The approved snapshot from the download step (offline snapshot_download would try the hub for xet files).
        snapshot = repo_dir(m["id"]) / "snapshots" / m["revision"]
        if not (snapshot / "config.json").is_file():
            raise SystemExit(f"{m['id']}: snapshot {m['revision']} not in the cache; run the download phase first")
        log(f"{m['id']}: exporting embedding (text-only FP32 IR)")
        manifest = {"model_id": m["id"], "revision": m["revision"], "source": {"snapshot": snapshot.name}}
        export_model.export_embedding(snapshot, target, manifest)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models-file", default="/config/models.yaml", type=Path)
    parser.add_argument("--extra", default="", help="comma-separated allowlisted IDs to seed besides the defaults")
    parser.add_argument("--phase", choices=["all", "download", "convert", "embedding"], default="all")
    parser.add_argument("--npu", action="store_true", help="also export each LLM for the NPU (<id>/npu)")
    args = parser.parse_args()
    models = load_models(args.models_file, [m for m in args.extra.split(",") if m])
    os.environ.pop("HF_TOKEN", None)
    os.environ.pop("HUGGING_FACE_HUB_TOKEN", None)
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

    if args.phase in ("all", "download"):
        for m in models:
            download(m)
    if args.phase == "embedding":
        export_embeddings(models)
    elif args.phase == "convert":
        convert(models, npu_llms(args.models_file) if args.npu else set())
    elif args.phase == "all":
        # optimum resolves snapshots under $HF_HOME/hub regardless of HF_HUB_CACHE, so point
        # that at the model cache too.
        hf_home = Path("/tmp/hf_home")  # nosec B108
        hf_home.mkdir(exist_ok=True)
        if not (hf_home / "hub").exists():
            (hf_home / "hub").symlink_to(CACHE_DIR)
        env = {
            **os.environ,
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_CACHE": str(CACHE_DIR),
            "HF_HOME": str(hf_home),
        }
        cmd = [
            sys.executable,
            __file__,
            "--phase",
            "convert",
            "--models-file",
            str(args.models_file),
            "--extra",
            ",".join(m["id"] for m in models),
            *(["--npu"] if args.npu else []),
        ]
        subprocess.run(cmd, env=env, check=True)
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
