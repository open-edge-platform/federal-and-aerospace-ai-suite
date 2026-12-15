#!/usr/bin/env python3
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""
visualize-metrics.py

Reads all CSVs from the extracted metrics directory, combines them into
a single wide CSV (aligned on timestamp), then plots every field over time
grouped by metric name.

Usage:
    python3 visualize-metrics.py ./extracted
    python3 visualize-metrics.py ./extracted --output-dir ./plots
"""

import argparse
import os
import sys

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec

# ---------------------------------------------------------------------------
# Load and combine
# ---------------------------------------------------------------------------


def load_csvs(input_dir: str) -> dict[str, pd.DataFrame]:
    """
    Returns { csv_stem: dataframe } for every CSV in the directory,
    skipping schema.json and index.txt.
    """
    dfs = {}
    for fname in sorted(os.listdir(input_dir)):
        if not fname.endswith(".csv"):
            continue
        path = os.path.join(input_dir, fname)
        try:
            df = pd.read_csv(path, parse_dates=["timestamp"])
            df = df.sort_values("timestamp").reset_index(drop=True)
            dfs[fname[:-4]] = df  # strip .csv from key
        except Exception as e:
            print(f"  [warn] skipping {fname}: {e}", file=sys.stderr)
    return dfs


def build_combined(dfs: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """
    Merges all dataframes on timestamp into one wide CSV.
    Columns are prefixed with the source filename stem to avoid collisions.
    """
    combined = None
    for stem, df in dfs.items():
        # drop tag columns from combined (keep them per-file only)
        tag_cols = [c for c in df.columns if c.startswith("tag.")]
        value_cols = [c for c in df.columns if c not in tag_cols and c != "timestamp"]

        renamed = df[["timestamp"] + value_cols].copy()
        renamed.columns = ["timestamp"] + [f"{stem}.{c}" for c in value_cols]

        if combined is None:
            combined = renamed
        else:
            combined = pd.merge_asof(
                combined.sort_values("timestamp"),
                renamed.sort_values("timestamp"),
                on="timestamp",
                direction="nearest",
                tolerance=pd.Timedelta("2s"),
            )

    return combined.sort_values("timestamp").reset_index(drop=True)


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------


def metric_name_from_stem(stem: str) -> str:
    """Extract the base metric name (before first __) from a file stem."""
    return stem.split("__")[0]


def plot_metrics(dfs: dict[str, pd.DataFrame], output_dir: str) -> None:
    """
    One plot file per unique metric name (e.g. cpu, mem, intel_powerstat_core).
    Each plot has one subplot per value field, with all tag variants overlaid.
    Includes statistical annotations (mean, std, min, max) on each subplot.
    """
    os.makedirs(output_dir, exist_ok=True)

    # Group stems by metric name
    by_metric: dict[str, list[str]] = {}
    for stem in dfs:
        name = metric_name_from_stem(stem)
        by_metric.setdefault(name, []).append(stem)

    for metric_name, stems in sorted(by_metric.items()):
        # Collect all field names across all variants of this metric
        all_fields: list[str] = []
        for stem in stems:
            df = dfs[stem]
            fields = [c for c in df.columns if c != "timestamp" and not c.startswith("tag.")]
            for f in fields:
                if f not in all_fields:
                    all_fields.append(f)

        if not all_fields:
            continue

        n = len(all_fields)
        # Create a figure with space below each plot for statistics and room for legend on the right
        fig = plt.figure(figsize=(18, 5 * n))
        height_ratios = [4, 1] * n  # Repeat [4, 1] for each field
        gs = GridSpec(n * 2, 1, figure=fig, height_ratios=height_ratios, hspace=0.4)

        axes = [fig.add_subplot(gs[i * 2, 0]) for i in range(n)]
        stat_axes = [fig.add_subplot(gs[i * 2 + 1, 0]) for i in range(n)]

        # Hide the stat axes borders and ticks - they're just for text
        for stat_ax in stat_axes:
            stat_ax.axis("off")

        fig.suptitle(metric_name, fontsize=16, fontweight="bold", y=0.995)

        for ax, stat_ax, field in zip(axes, stat_axes, all_fields, strict=True):
            plotted_stems = []

            for stem in stems:
                df = dfs[stem]
                if field not in df.columns:
                    continue

                # Build a readable label from tag columns
                tag_cols = [c for c in df.columns if c.startswith("tag.")]
                if tag_cols:
                    tag_parts = []
                    for tc in tag_cols:
                        val = df[tc].iloc[0] if not df[tc].empty else "?"
                        key = tc.replace("tag.", "")
                        tag_parts.append(f"{key}={val}")
                    label = ", ".join(tag_parts)
                else:
                    label = metric_name

                # Calculate statistics for THIS specific line
                values = df[field].dropna()
                if len(values) > 0:
                    mean_val = np.mean(values)
                    std_val = np.std(values)
                    min_val = np.min(values)
                    max_val = np.max(values)
                    median_val = np.median(values)

                    # Convert frequency from kHz to MHz for readability if it looks like a frequency
                    display_mean = mean_val
                    display_std = std_val
                    display_min = min_val
                    display_max = max_val
                    unit_suffix = ""

                    # Heuristic: if field contains "frequency" and values are in a reasonable kHz range
                    if "frequency" in field.lower() and mean_val > 100000 and mean_val < 10000000:
                        display_mean = mean_val / 1000.0
                        display_std = std_val / 1000.0
                        display_min = min_val / 1000.0
                        display_max = max_val / 1000.0
                        unit_suffix = " MHz"

                    # Add stats to label
                    label_with_stats = (
                        f"{label}\n  μ={display_mean:.1f}{unit_suffix}, σ={display_std:.1f}{unit_suffix}, "
                        f"min={display_min:.1f}{unit_suffix}, max={display_max:.1f}{unit_suffix}"
                    )

                    # Plot the line
                    line = ax.plot(df["timestamp"], df[field], linewidth=1.2, label=label_with_stats, alpha=0.8)

                    plotted_stems.append(
                        {
                            "stem": stem,
                            "values": values,
                            "df": df,
                            "field": field,
                            "mean": mean_val,
                            "std": std_val,
                            "min": min_val,
                            "max": max_val,
                            "median": median_val,
                            "display_mean": display_mean,
                            "display_std": display_std,
                            "display_min": display_min,
                            "display_max": display_max,
                            "unit_suffix": unit_suffix,
                            "color": line[0].get_color(),
                        }
                    )

            # Now add mean lines and std shading for ALL plotted stems
            for ps in plotted_stems:
                # Add mean line for this specific variant (different color per plot)
                ax.axhline(ps["mean"], color=ps["color"], linestyle="--", linewidth=1.0, alpha=0.5)

                # Add shaded region for ±1 std for this line
                # Use the timestamp range from the data for accurate fill_between
                timestamps = ps["df"]["timestamp"]
                if len(timestamps) > 0:
                    ax.fill_between(
                        timestamps, ps["mean"] - ps["std"], ps["mean"] + ps["std"], alpha=0.05, color=ps["color"]
                    )

            # Show stats in the right panel (stat_ax)
            if len(plotted_stems) >= 1:
                # Create statistics text showing all variants
                stats_lines = []
                for ps in plotted_stems:
                    stats_lines.append(f"{ps['stem']}")
                    stats_lines.append(f"  μ={ps['display_mean']:.1f}{ps['unit_suffix']}")
                    stats_lines.append(f"  σ={ps['display_std']:.1f}{ps['unit_suffix']}")
                    stats_lines.append(f"  min={ps['display_min']:.1f}{ps['unit_suffix']}")
                    stats_lines.append(f"  max={ps['display_max']:.1f}{ps['unit_suffix']}")
                    if ps["unit_suffix"]:
                        display_median = ps["median"] / 1000.0
                    else:
                        display_median = ps["median"]
                    stats_lines.append(f"  median={display_median:.1f}{ps['unit_suffix']}")
                    stats_lines.append("")  # blank line between variants

                stats_text = "\n".join(stats_lines)

                # Place statistics text on the right axis
                stat_ax.text(
                    0.05,
                    0.95,
                    stats_text,
                    transform=stat_ax.transAxes,
                    fontsize=8,
                    verticalalignment="top",
                    family="monospace",
                    bbox=dict(boxstyle="round,pad=0.5", facecolor="wheat", alpha=0.9, edgecolor="gray"),
                )

            ax.set_ylabel(field, fontsize=11, fontweight="bold")
            ax.grid(True, alpha=0.25, linestyle="-", linewidth=0.5)
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))

            if plotted_stems:
                # Place legend outside the plot area to the right
                ax.legend(
                    fontsize=8,
                    loc="upper left",
                    bbox_to_anchor=(1.01, 1),
                    framealpha=0.95,
                    edgecolor="gray",
                    fancybox=True,
                )

            # Improve tick label size
            ax.tick_params(axis="both", which="major", labelsize=9)

        fig.autofmt_xdate(rotation=45, ha="right")
        plt.tight_layout()

        out_path = os.path.join(output_dir, f"{metric_name}.png")
        plt.savefig(out_path, dpi=150, bbox_inches="tight")
        plt.close(fig)
        print(f"  [{metric_name}]  -> {out_path}  ({n} fields, {len(stems)} variant(s))")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(description="Combine extracted metric CSVs and plot each field over time.")
    parser.add_argument("input_dir", help="Directory produced by extract-metrics.py")
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Where to write plots and combined CSV (default: <input_dir>/plots)",
    )
    args = parser.parse_args()

    if not os.path.isdir(args.input_dir):
        print(f"ERROR: not a directory: {args.input_dir}", file=sys.stderr)
        sys.exit(1)

    output_dir = args.output_dir or os.path.join(args.input_dir, "plots")

    print(f"Loading CSVs from '{args.input_dir}' ...")
    dfs = load_csvs(args.input_dir)
    if not dfs:
        print("ERROR: no CSV files found.", file=sys.stderr)
        sys.exit(1)
    print(f"  {len(dfs)} files loaded: {sorted(dfs.keys())}")

    print("\nBuilding combined CSV ...")
    combined = build_combined(dfs)
    os.makedirs(output_dir, exist_ok=True)
    combined_path = os.path.join(output_dir, "combined.csv")
    combined.to_csv(combined_path, index=False)
    print(f"  -> {combined_path}  ({len(combined)} rows, {len(combined.columns)} columns)")

    print("\nPlotting ...")
    plot_metrics(dfs, output_dir)

    print(f"\nDone — plots and combined CSV in '{output_dir}/'")


if __name__ == "__main__":
    main()
