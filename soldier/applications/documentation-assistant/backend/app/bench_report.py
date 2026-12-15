# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Benchmark reports: CSV and self-contained HTML (inline SVG charts, no scripts)."""

from __future__ import annotations

import csv
import datetime as dt
import html
import io

STAGE_TITLES = {"llm": "LLM", "embedding": "Embedding", "reranker": "Reranker"}

# key -> (label, unit, digits, higher_is_better)
METRICS = {
    "load_s": ("Model load", "s", 1, False),
    "index_s": ("Index corpus", "s", 2, False),
    "pages_per_s": ("Index rate", "pages/s", 2, True),
    "ttft_p50_ms": ("TTFT p50", "ms", 0, False),
    "ttft_p95_ms": ("TTFT p95", "ms", 0, False),
    "tpot_p50_ms": ("TPOT p50", "ms", 1, False),
    "tokens_per_s_mean": ("Decode rate", "tok/s", 1, True),
    "e2e_p50_ms": ("E2E p50", "ms", 0, False),
    "e2e_p95_ms": ("E2E p95", "ms", 0, False),
    "completion_tokens_mean": ("Answer length", "tokens", 0, None),
    "samples": ("Samples", "", 0, None),
    "cpu_util_pct": ("CPU util", "%", 0, None),
    "gpu_util_pct": ("GPU util", "%", 0, None),
    "npu_util_pct": ("NPU util", "%", 0, None),
    "cpu_power_w": ("Package power", "W", 1, False),
    "gpu_power_w": ("GPU power", "W", 1, False),
    "npu_power_w": ("NPU power", "W", 2, False),
    "mem_peak_gb": ("Peak memory", "GB", 1, False),
}
PLATFORM = ["cpu_util_pct", "gpu_util_pct", "npu_util_pct", "cpu_power_w", "gpu_power_w", "npu_power_w", "mem_peak_gb"]
STAGE_VIEW = {
    "llm": {
        "columns": [
            "load_s",
            "ttft_p50_ms",
            "ttft_p95_ms",
            "tpot_p50_ms",
            "tokens_per_s_mean",
            "e2e_p50_ms",
            "completion_tokens_mean",
            "samples",
        ],
        "charts": ["tokens_per_s_mean", "ttft_p50_ms"],
    },
    "embedding": {
        "columns": ["load_s", "index_s", "pages_per_s", "ttft_p50_ms", "e2e_p50_ms", "samples"],
        "charts": ["pages_per_s", "index_s"],
    },
    "reranker": {
        "columns": ["load_s", "ttft_p50_ms", "ttft_p95_ms", "e2e_p50_ms", "samples"],
        "charts": ["ttft_p50_ms", "load_s"],
    },
}
CSV_COLUMNS = ["run_id", "stage", "model", "device", "status", "error", *METRICS, "token_count_method"]
NOTES = [
    "Each row restarts chatqna-core with one model on one device; the other stages keep the saved settings.",
    "Index corpus: time to embed the 12-page benchmark corpus (PDF parsing, chunking and embedding).",
    "TTFT includes query embedding, retrieval, reranking and LLM prefill (no per-stage timings in chatqna-core).",
    "Decode rate and TPOT use the LLM's own tokenizer when it is in the model cache, otherwise a character estimate.",
    "Platform values are averages over the job (peak for memory), sampled at 1 Hz from metrics-manager.",
]


def fmt(key: str, value) -> str:
    if value is None:
        return "-"
    if isinstance(value, (int, float)):
        digits = METRICS.get(key, ("", "", 1, None))[2]
        return f"{value:,.{digits}f}"
    return str(value)


def label(key: str) -> str:
    name, unit, _, _ = METRICS[key]
    return f"{name} ({unit})" if unit else name


def _when(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if ts else "-"


def _duration(run: dict) -> str:
    if not run.get("finished_at"):
        return "-"
    s = int(run["finished_at"] - run["created_at"])
    return f"{s // 60} min {s % 60:02d} s"


def stage_jobs(run: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for job in run["jobs"]:
        out.setdefault(job["stage"], []).append(job)
    return out


def best(jobs: list[dict], key: str) -> float | None:
    higher = METRICS[key][3]
    values = [j["metrics"].get(key) for j in jobs if j["status"] == "ok" and j["metrics"].get(key) is not None]
    if higher is None or len(set(values)) < 2:
        return None
    return max(values) if higher else min(values)


def summary_rows(run: dict) -> list[tuple[str, str]]:
    base = run.get("baseline", {})
    workload = run.get("workload", {})
    corpus = run.get("corpus", {})
    return [
        ("Run", run["id"]),
        ("Started", _when(run["created_at"])),
        ("Duration", _duration(run)),
        ("Status", run["status"] + (f" ({run['error']})" if run.get("error") else "")),
        (
            "Preset",
            f"{run['preset']}: {len(workload.get('questions', []))} question(s) x {workload.get('reps')} rep(s), "
            f"{workload.get('warmup')} warmup",
        ),
        ("Corpus", f"{corpus.get('file')} ({corpus.get('pages')} pages, sha256 {str(corpus.get('sha256', ''))[:12]})"),
        (
            "Saved settings",
            ", ".join(
                f"{STAGE_TITLES[s]} {base.get('models', {}).get(s)} on {base.get('devices', {}).get(s)}"
                for s in STAGE_TITLES
                if s in base.get("models", {})
            ),
        ),
        ("Devices found", ", ".join(run.get("devices_available") or []) or "-"),
        ("App version", str(run.get("version", "-"))),
    ]


# --- CSV -----------------------------------------------------------------------------


def _cell(value):
    # Spreadsheets run cells starting with these as formulas.
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return "" if value is None else value


def to_csv(run: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    for job in run["jobs"]:
        m = job.get("metrics") or {}
        row = [run["id"], job["stage"], job["model"], job["device"], job["status"], job.get("error")]
        row += [m.get(k) for k in METRICS] + [m.get("token_count_method")]
        writer.writerow([_cell(v) for v in row])
    return buf.getvalue()


# --- HTML ----------------------------------------------------------------------------

CSS = """
:root{--ink:#14202e;--muted:#5b6b7d;--line:#d7dee6;--bar:#0b7fab;--best:#0a7d4f;--bg:#fff;--soft:#f3f6f9}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1120px;margin:0 auto;padding:40px 32px 64px}
h1{font-size:28px;line-height:1.2;margin:0 0 4px;font-weight:650}h2{font-size:20px;margin:40px 0 12px;font-weight:650}
h3{font-size:14px;margin:20px 0 8px;font-weight:600;color:var(--muted)}
.lede{color:var(--muted);margin:0 0 24px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 24px;margin:0;padding:16px 20px;
background:var(--soft);border-radius:6px}
dt{color:var(--muted)}dd{margin:0;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{font-weight:600;color:var(--muted);font-size:12px;vertical-align:bottom;white-space:normal}
th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){text-align:left}
td.best{color:var(--best);font-weight:650}tr.off td{color:var(--muted)}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px 32px}
svg text{font:12px system-ui,sans-serif;fill:var(--ink)}svg .v{font-variant-numeric:tabular-nums}
ul.notes{color:var(--muted);padding-left:18px}footer{margin-top:40px;color:var(--muted);font-size:12px}
@media print{main{padding:0}h2{break-after:avoid}table,svg{break-inside:avoid}}
"""


def _bar_svg(jobs: list[dict], key: str) -> str:
    rows = [
        (f"{j['model'].split('/')[-1]} on {j['device']}", j["metrics"].get(key))
        for j in jobs
        if j["status"] == "ok" and j["metrics"].get(key) is not None
    ]
    if not rows:
        return ""
    name, unit, _, higher = METRICS[key]
    top = max(v for _, v in rows) or 1
    best_v = best(jobs, key)
    row_h, label_w, bar_w, value_w = 26, 210, 220, 80
    height = 24 + row_h * len(rows)
    parts = [
        f'<svg role="img" viewBox="0 0 {label_w + bar_w + value_w} {height}" width="100%" '
        f'aria-label="{html.escape(name)}">',
        f'<text x="0" y="14" font-weight="600">{html.escape(name)}'
        f"{' (' + html.escape(unit) + ')' if unit else ''}, {'higher' if higher else 'lower'} is better</text>",
    ]
    for i, (text, value) in enumerate(rows):
        y = 24 + i * row_h
        w = max(2, value / top * bar_w)
        color = "var(--best)" if value == best_v else "var(--bar)"
        parts.append(f'<text x="0" y="{y + 16}">{html.escape(text)}</text>')
        parts.append(f'<rect x="{label_w}" y="{y + 4}" width="{w:.1f}" height="16" rx="2" fill="{color}"/>')
        parts.append(f'<text class="v" x="{label_w + w + 6:.1f}" y="{y + 16}">{html.escape(fmt(key, value))}</text>')
    parts.append("</svg>")
    return "".join(parts)


def to_html(run: dict) -> str:
    e = html.escape
    out = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>Benchmark {e(run['id'][:8])}, {e(_when(run['created_at']))}</title>"
        f"<style>{CSS}</style></head><body><main>",
        "<h1>Handheld User Documentation Assistant benchmark</h1>",
        f'<p class="lede">{e(_when(run["created_at"]))}, {e(run["preset"])} preset, '
        f"{sum(1 for j in run['jobs'] if j['status'] == 'ok')} of {len(run['jobs'])} combinations completed</p><dl>",
    ]
    out += [f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in summary_rows(run)]
    out.append("</dl>")
    for stage, jobs in stage_jobs(run).items():
        view = STAGE_VIEW[stage]
        out.append(f"<h2>{e(STAGE_TITLES[stage])}</h2>")
        charts = "".join(_bar_svg(jobs, k) for k in view["charts"])
        if charts:
            out.append(f'<div class="charts">{charts}</div>')
        for title, cols in (("Results", view["columns"]), ("Platform during the job", PLATFORM)):
            out.append(f'<h3>{e(title)}</h3><div class="scroll"><table><thead><tr><th>Model</th><th>Device</th>')
            out += [f"<th>{e(label(k))}</th>" for k in cols]
            out.append("<th>Status</th></tr></thead><tbody>")
            bests = {k: best(jobs, k) for k in cols}
            for j in jobs:
                m = j.get("metrics") or {}
                off = j["status"] != "ok"
                row_cls = ' class="off"' if off else ""
                out.append(f"<tr{row_cls}><td>{e(j['model'])}</td><td>{e(j['device'])}</td>")
                for k in cols:
                    is_best = not off and m.get(k) is not None and m.get(k) == bests[k]
                    cell_cls = ' class="best"' if is_best else ""
                    out.append(f"<td{cell_cls}>{e(fmt(k, m.get(k)))}</td>")
                status = j["status"] + (f": {j['error']}" if j.get("error") else "")
                out.append(f"<td>{e(status)}</td></tr>")
            out.append("</tbody></table></div>")
    out.append('<h2>Method</h2><ul class="notes">')
    out += [f"<li>{e(n)}</li>" for n in NOTES]
    out.append(
        f"</ul><footer>Generated {e(_when(dt.datetime.now(dt.timezone.utc).timestamp()))}. "
        f"Best values per stage are highlighted.</footer></main></body></html>"
    )
    return "".join(out)
