#!/usr/bin/env python3
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""`make check`: host prerequisites. Standard library only, no network calls.

Uses the same check module as the in-app Prerequisites page (backend/app/prereq.py) and
writes data/host/prereq-host.json, which the backend shows next to its live checks.

  scripts/check.py            human output, exit 1 on a blocking failure
  scripts/check.py --json     JSON report on stdout
  PREREQ_INJECT_FAIL=gpu,models scripts/check.py   inject failures (testing)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent


def load_prereq():
    spec = importlib.util.spec_from_file_location("doc_assistant_prereq", APP_DIR / "backend" / "app" / "prereq.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    parser.add_argument("--data-dir", type=Path, default=APP_DIR / "data")
    parser.add_argument("--no-write", action="store_true", help="do not write data/host/prereq-host.json")
    args = parser.parse_args()

    prereq = load_prereq()
    rep = prereq.report(prereq.host_checks(APP_DIR, args.data_dir), "host")
    if not args.no_write:
        out = args.data_dir / "host" / "prereq-host.json"
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"warning: could not write {out}: {exc}", file=sys.stderr)
    print(json.dumps(rep, indent=2) if args.json else prereq.format_human(rep))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
