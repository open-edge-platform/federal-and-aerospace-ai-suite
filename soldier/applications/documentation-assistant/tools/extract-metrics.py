#!/usr/bin/env python3
"""
extract-metrics.py

Reads a JSONL telegraf metrics file, discovers all metric names and their
tag dimensions, then saves each unique (name + tag combination) as a
separate CSV file.

Usage:
    python3 extract-metrics.py metrics.jsonl [--output-dir ./extracted]
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict

import pandas as pd


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def safe_filename(s: str) -> str:
    """Convert an arbitrary string to a safe filename component."""
    return re.sub(r"[^\w\-]", "_", s)


def load_jsonl(path: str) -> pd.DataFrame:
    records = []
    with open(path) as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"  [warn] line {lineno}: skipping malformed JSON — {e}", file=sys.stderr)
    if not records:
        print("ERROR: no valid JSON lines found in file.", file=sys.stderr)
        sys.exit(1)
    return pd.DataFrame(records)


def flatten_row(row: pd.Series) -> pd.Series:
    """Expand tags and fields dicts into flat columns on a single row."""
    tags   = row.get("tags")   or {}
    fields = row.get("fields") or {}
    flat = {"timestamp": row.get("timestamp"), "name": row.get("name")}
    flat.update({f"tag.{k}": v for k, v in tags.items()})
    flat.update(fields)
    return pd.Series(flat)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def discover(df: pd.DataFrame) -> dict:
    """
    Returns a dict:
        { metric_name: { "tag_keys": [...], "field_keys": [...] } }
    """
    schema = {}
    for name, group in df.groupby("name"):
        tag_keys   = set()
        field_keys = set()
        for _, row in group.iterrows():
            tag_keys.update((row.get("tags")   or {}).keys())
            field_keys.update((row.get("fields") or {}).keys())
        schema[name] = {
            "tag_keys":   sorted(tag_keys),
            "field_keys": sorted(field_keys),
        }
    return schema


def print_schema(schema: dict) -> None:
    print("\n=== Discovered schema ===")
    for name, info in sorted(schema.items()):
        print(f"\n  {name}")
        if info["tag_keys"]:
            print(f"    tags  : {info['tag_keys']}")
        else:
            print(f"    tags  : (none)")
        print(f"    fields: {info['field_keys']}")
    print()


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------

def extract_and_save(df: pd.DataFrame, schema: dict, output_dir: str) -> None:
    os.makedirs(output_dir, exist_ok=True)

    # 1. Save schema summary
    schema_path = os.path.join(output_dir, "schema.json")
    with open(schema_path, "w") as f:
        json.dump(schema, f, indent=2)
    print(f"  [schema]  {schema_path}")

    # 2. Per metric-name processing
    saved_files = []
    for name, group in df.groupby("name"):
        info      = schema[name]
        tag_keys  = info["tag_keys"]

        # Flatten every row into tag.* + field columns
        flat = group.apply(flatten_row, axis=1)
        flat["timestamp"] = pd.to_datetime(flat["timestamp"], unit="s", utc=True)
        flat = flat.sort_values("timestamp").reset_index(drop=True)

        # Telegraf emits each field as a separate record even when they share
        # the same timestamp and tags — collapse them into one row per timestamp+tags
        group_cols = ["timestamp"] + [c for c in flat.columns if c.startswith("tag.")]
        flat = flat.groupby(group_cols, dropna=False).first().reset_index()

        if not tag_keys:
            # No sub-dimensions — single file for this metric
            out_path = os.path.join(output_dir, f"{safe_filename(name)}.csv")
            flat.drop(columns=["name"], errors="ignore").to_csv(out_path, index=False)
            print(f"  [{name}]  -> {out_path}  ({len(flat)} rows)")
            saved_files.append(out_path)
        else:
            # Split by unique combination of tag values
            tag_cols = [f"tag.{k}" for k in tag_keys if f"tag.{k}" in flat.columns]

            if not tag_cols:
                # Tags declared but all values were null/missing
                out_path = os.path.join(output_dir, f"{safe_filename(name)}.csv")
                flat.drop(columns=["name"], errors="ignore").to_csv(out_path, index=False)
                print(f"  [{name}]  -> {out_path}  ({len(flat)} rows, no tag values)")
                saved_files.append(out_path)
                continue

            groups = flat.groupby(tag_cols, dropna=False)
            for tag_vals, sub in groups:
                # Build filename suffix from tag values
                if isinstance(tag_vals, str):
                    tag_vals = (tag_vals,)
                suffix_parts = []
                for col, val in zip(tag_cols, tag_vals):
                    key = col.replace("tag.", "")
                    suffix_parts.append(f"{safe_filename(key)}-{safe_filename(str(val))}")
                suffix = "__".join(suffix_parts)

                out_path = os.path.join(
                    output_dir,
                    f"{safe_filename(name)}__{suffix}.csv"
                )
                sub.drop(columns=["name"], errors="ignore").to_csv(out_path, index=False)
                print(f"  [{name}]  -> {out_path}  ({len(sub)} rows)")
                saved_files.append(out_path)

    # 3. Index file listing everything produced
    index_path = os.path.join(output_dir, "index.txt")
    with open(index_path, "w") as f:
        f.write("\n".join(saved_files) + "\n")
    print(f"\n  [index]   {index_path}")
    print(f"\nDone — {len(saved_files)} CSV files written to '{output_dir}/'")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Extract Telegraf JSONL metrics into per-dimension CSV files.")
    parser.add_argument("input",       help="Path to the .jsonl metrics file")
    parser.add_argument("--output-dir", default="./extracted", help="Directory for output files (default: ./extracted)")
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        print(f"ERROR: file not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    print(f"Loading {args.input} ...")
    df = load_jsonl(args.input)
    print(f"  {len(df)} records loaded")

    schema = discover(df)
    print_schema(schema)

    print(f"Extracting to '{args.output_dir}/' ...")
    extract_and_save(df, schema, args.output_dir)


if __name__ == "__main__":
    main()
