# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Command line helpers used by the Makefile (run inside the backend image).

python -m app.cli render-config   write chatqna config.yaml for the current settings
python -m app.cli architecture    write architecture.json (static, from compose + settings)
python -m app.cli models-lock     write models.lock.json for the seeded model cache
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

import yaml

from . import architecture
from . import chatqna_config as cc
from .config import load_config
from .db import Database
from .settings import NPU_EXPORT_DIR, Catalog, SettingsStore, npu_export_complete


def _settings(cfg) -> tuple[Catalog, SettingsStore]:
    """Uses the user's saved settings when the app database exists, else the defaults."""
    catalog = Catalog(cfg.config_dir, cfg.allow_experimental)
    if cfg.db_path.exists():
        db = Database(cfg.db_path)
    else:
        db = Database(Path(tempfile.mkdtemp()) / "settings.sqlite3")
    return catalog, SettingsStore(cfg.config_dir, db, catalog, cfg.default_devices)


def render_config(args) -> int:
    cfg = load_config()
    catalog, store = _settings(cfg)
    text = cc.render_config(store.current(), catalog, cc.load_prompts(cfg.config_dir))
    if args.stdout:
        sys.stdout.write(text)
    else:
        cc.write_config(cfg.chatqna_config_dir, text)
        print(f"wrote {cc.config_path(cfg.chatqna_config_dir)}")
    return 0


def write_architecture(args) -> int:
    cfg = load_config()
    catalog, store = _settings(cfg)
    data = architecture.build(
        architecture.load_compose(cfg.compose_file),
        catalog,
        store.current(),
        architecture.load_env_file(cfg.config_dir / "images.env"),
    )
    Path(args.out).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def models_lock(args) -> int:
    """Records what was seeded: HF revision, converted IR hash and sizes. Fails on revision drift.

    With --npu (the device has an NPU), every seeded LLM whose NPU placement is not `unsupported`
    also needs its NPU export (`<id>/npu`).
    """
    cfg = load_config()
    cache = cfg.model_cache_dir
    catalog = Catalog(cfg.config_dir)
    with (cfg.config_dir / "models.yaml").open(encoding="utf-8") as f:
        models = yaml.safe_load(f)["models"]
    wanted = set(args.models.split(",")) if args.models else None
    entries, errors = [], []
    for m in models:
        seeded = (cache / m["id"] / "openvino_model.xml").is_file()
        if wanted is not None and m["id"] not in wanted and not seeded:
            entries.append({**_lock_fields(m), "seeded": False})
            continue
        ref_path = cache / ("models--" + m["id"].replace("/", "--")) / "refs" / "main"
        ref = ref_path.read_text().strip() if ref_path.is_file() else None
        if not seeded or ref is None:
            if m.get("seed") == "default" or (wanted and m["id"] in wanted):
                errors.append(f"{m['id']}: not seeded")
            entries.append({**_lock_fields(m), "seeded": False})
            continue
        if ref != m["revision"]:
            errors.append(f"{m['id']}: cache revision {ref} != approved {m['revision']}")
        entry = {
            **_lock_fields(m),
            "seeded": True,
            "cache_revision": ref,
            "files": _ir_files(cache / m["id"], args.deep),
        }
        if m["stage"] == "llm":
            npu_dir = cache / m["id"] / NPU_EXPORT_DIR
            if npu_export_complete(npu_dir):
                entry["npu_files"] = _ir_files(npu_dir, args.deep)
            elif args.npu and catalog.placement(m["id"], "NPU")["status"] != "unsupported":
                errors.append(f"{m['id']}: NPU export ({NPU_EXPORT_DIR}/) not seeded")
        entries.append(entry)
    lock = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "models": entries}
    out = cache / "models.lock.json"
    if errors:
        # No lock for an incomplete or drifted cache: `make check` then reports it as missing.
        out.unlink(missing_ok=True)
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    out.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _ir_files(path: Path, deep: bool) -> dict:
    files = {}
    for name in ("openvino_model.xml", "openvino_model.bin"):
        p = path / name
        files[name] = {"bytes": p.stat().st_size, **({"sha256": _sha256(p)} if name.endswith(".xml") or deep else {})}
    return files


def _lock_fields(m: dict) -> dict:
    return {k: m.get(k) for k in ("id", "stage", "revision", "license", "publisher", "provenance")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("render-config")
    p.add_argument("--stdout", action="store_true")
    p.set_defaults(func=render_config)
    p = sub.add_parser("architecture")
    p.add_argument("--out", default="/host/architecture.json")
    p.set_defaults(func=write_architecture)
    p = sub.add_parser("models-lock")
    p.add_argument("--models", default="", help="comma-separated model IDs that were seeded")
    p.add_argument("--deep", action="store_true", help="also hash the weight files")
    p.add_argument("--npu", action="store_true", help="require the NPU export of every seeded LLM")
    p.set_defaults(func=models_lock)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
