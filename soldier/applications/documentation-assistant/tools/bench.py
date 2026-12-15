#!/usr/bin/env python3
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Benchmark driver and report for `make benchmark`. Standard library only.

  bench.py ask     --base-url URL --questions eval/questions.jsonl --out DIR/answers.jsonl
  bench.py report  --run-dir DIR

`ask` replays ground-truth questions through the app API (`/api/v1/ask`, the same path as the
UI) and stores one record per question: IDs, gold pages, what was retrieved and cited, and the
timing metrics. No answer text is stored, so reports contain no document text.

`report` combines the answer records, the metrics-manager JSONL of every scenario window
(platform series + app KPIs on one time base), `docker stats` samples and the hardware report
into `DIR/report.md` with a deterministic evaluation: page hit@k, MRR@k, page-level citation
precision, citation recall, out-of-corpus refusal and false refusal, plus a MIN_RELEVANCE
calibration table.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

THRESHOLDS = [0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5]


# --- HTTP / SSE -----------------------------------------------------------------


def _opener() -> urllib.request.OpenerDirector:
    # Never route benchmark traffic through a proxy (the app is local).
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get_json(opener, url: str) -> dict:
    with opener.open(url, timeout=30) as resp:
        return json.load(resp)


def ask(opener, base_url: str, question: str, timeout_s: float) -> dict:
    req = urllib.request.Request(
        f"{base_url}/api/v1/ask",
        data=json.dumps({"question": question}).encode(),
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
        method="POST",
    )
    answer, error, event, data = None, None, "message", []
    with opener.open(req, timeout=timeout_s) as resp:
        for raw in resp:
            line = raw.decode("utf-8").rstrip("\r\n")
            if line == "":
                if data:
                    payload = "\n".join(data)
                    if event == "answer":
                        answer = json.loads(payload)
                    elif event == "error":
                        error = json.loads(payload)
                event, data = "message", []
            elif line.startswith(":"):
                continue
            elif line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
    return {"answer": answer, "error": error}


# --- ask ------------------------------------------------------------------------


def load_questions(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def select(questions: list[dict], loaded: set[str], langs: set[str], limit: int | None) -> list[dict]:
    out = []
    for q in questions:
        if q["lang"] not in langs:
            continue
        if q["answer_type"] != "out_of_corpus" and q["gold_doc"] not in loaded:
            continue
        out.append(q)
    return out[:limit] if limit else out


def page_key(item: dict) -> tuple[str | None, int | None]:
    return item.get("doc_name"), item.get("page")


def cmd_ask(args) -> int:
    opener = _opener()
    docs = get_json(opener, f"{args.base_url}/api/v1/documents")
    loaded = {d["name"] for d in docs.get("documents", []) if d.get("status") == "indexed"}
    questions = select(load_questions(Path(args.questions)), loaded, set(args.lang.split(",")), args.limit)
    if not questions:
        print("no questions match the loaded documents; load the demo corpus first (Demo page or /api/v1/demo/load)")
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"asking {len(questions)} questions (loaded: {', '.join(sorted(loaded)) or 'none'})")
    with out.open("w", encoding="utf-8") as f:
        for i, q in enumerate(questions, 1):
            t0 = time.time()
            try:
                result = ask(opener, args.base_url, q["question"], args.timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                result = {"answer": None, "error": {"code": "transport", "message": str(exc)}}
            t1 = time.time()
            a = result["answer"] or {}
            rec = {
                "id": q["id"],
                "lang": q["lang"],
                "corpus": q["corpus"],
                "answer_type": q["answer_type"],
                "gold_doc": q["gold_doc"],
                "gold_pages": q["gold_pages"],
                "t_start": t0,
                "t_end": t1,
                "error": result["error"],
                "grounded": a.get("grounded"),
                "refusal_reason": a.get("refusal_reason"),
                "language": a.get("language"),
                "steps": len(a.get("steps") or []),
                "uncited_steps": len(a.get("uncited_steps") or []),
                "cited": [list(page_key(c)) for c in a.get("citations") or []],
                "citations_per_step": [len(s.get("citations") or []) for s in a.get("steps") or []],
                "retrieved": [
                    [r.get("doc_name"), r.get("page"), r.get("relevance_score")] for r in a.get("retrieved") or []
                ],
                "metrics": {k: v for k, v in (a.get("metrics") or {}).items() if k != "devices"},
                "devices": (a.get("metrics") or {}).get("devices"),
            }
            f.write(json.dumps(rec) + "\n")
            f.flush()
            state = "error" if rec["error"] else ("grounded" if rec["grounded"] else f"refused:{rec['refusal_reason']}")
            print(f"  [{i}/{len(questions)}] {q['id']:<10} {state:<28} {t1 - t0:6.1f} s", flush=True)
            if args.interval and i < len(questions):
                time.sleep(args.interval)
    return 0


# --- evaluation -------------------------------------------------------------------


def evaluate(records: list[dict], min_relevance: float | None) -> dict:
    in_corpus = [r for r in records if r["answer_type"] != "out_of_corpus" and not r["error"]]
    ooc = [r for r in records if r["answer_type"] == "out_of_corpus" and not r["error"]]
    hits, rr, k_values = [], [], []
    prec_num = prec_den = 0
    recall = []
    for r in in_corpus:
        gold = {(r["gold_doc"], p) for p in r["gold_pages"]}
        ranked = []
        for doc, page, _ in r["retrieved"]:
            if (doc, page) not in ranked:
                ranked.append((doc, page))
        k_values.append(len(r["retrieved"]))
        rank = next((i for i, key in enumerate(ranked, 1) if key in gold), None)
        hits.append(1.0 if rank else 0.0)
        rr.append(1.0 / rank if rank else 0.0)
        if r["grounded"]:
            cited = {tuple(c) for c in r["cited"]}
            prec_num += len(cited & gold)
            prec_den += len(cited)
        recall.append(len({tuple(c) for c in r["cited"]} & gold) / len(gold) if gold else 0.0)
    refused_ooc = [r for r in ooc if r["grounded"] is False]
    false_refusals = [r for r in in_corpus if r["grounded"] is False]
    calibration = []
    for t in THRESHOLDS:

        def top(r):
            return max((s for _, _, s in r["retrieved"] if s is not None), default=0.0)

        calibration.append(
            {
                "threshold": t,
                "ooc_refused": _ratio(sum(top(r) < t for r in ooc), len(ooc)),
                "in_corpus_refused_by_threshold": _ratio(sum(top(r) < t for r in in_corpus), len(in_corpus)),
                "in_corpus_hit_lost": _ratio(
                    sum(top(r) < t and h for r, h in zip(in_corpus, hits, strict=True)), len(in_corpus)
                ),
            }
        )
    return {
        "n_in_corpus": len(in_corpus),
        "n_ooc": len(ooc),
        "n_errors": sum(1 for r in records if r["error"]),
        "k": max(k_values) if k_values else 0,
        "hit_at_k": _mean(hits),
        "mrr_at_k": _mean(rr),
        "citation_precision_page": _ratio(prec_num, prec_den),
        "citation_recall": _mean(recall),
        "ooc_refusal": _ratio(len(refused_ooc), len(ooc)),
        "false_refusal": _ratio(len(false_refusals), len(in_corpus)),
        "uncited_steps": sum(r["uncited_steps"] for r in records),
        "steps": sum(r["steps"] for r in records),
        "calibration": calibration,
        "min_relevance": min_relevance,
    }


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _ratio(a: float, b: float) -> float | None:
    return a / b if b else None


def pct(values: list[float], q: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    idx = (len(values) - 1) * q
    lo, hi = math.floor(idx), math.ceil(idx)
    return values[lo] + (values[hi] - values[lo]) * (idx - lo)


# --- platform metrics ---------------------------------------------------------------


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def platform_summary(rows: list[dict]) -> dict:
    series: dict[str, list[float]] = defaultdict(list)
    names = defaultdict(int)
    kpis = 0
    ts = [r.get("timestamp") for r in rows if isinstance(r.get("timestamp"), (int, float))]
    for r in rows:
        name, fields, tags = r.get("name"), r.get("fields") or {}, r.get("tags") or {}
        names[name] += 1
        if name == "cpu" and tags.get("cpu") == "cpu-total" and "usage_idle" in fields:
            series["cpu_busy_pct"].append(100.0 - fields["usage_idle"])
        elif name == "mem" and "used" in fields:
            series["mem_used_gb"].append(fields["used"] / 1e9)
        elif name == "docassist":
            kpis += 1
        for key in ("current_power_consumption_watts", "power_w", "frequency_hz", "temperature_c"):
            if key in fields and isinstance(fields[key], (int, float)):
                series[f"{name}.{key}"].append(fields[key])
    return {
        "rows": len(rows),
        "names": dict(names),
        "app_kpi_rows": kpis,
        "span_s": (max(ts) - min(ts)) if ts else 0,
        "stats": {k: {"mean": statistics.fmean(v), "max": max(v)} for k, v in series.items() if v},
    }


def docker_stats_summary(path: Path) -> dict:
    per: dict[str, dict[str, list[float]]] = defaultdict(lambda: {"cpu": [], "mem": []})
    for r in load_jsonl(path):
        name = r.get("Name") or r.get("name")
        try:
            cpu = float(str(r.get("CPUPerc", "0")).rstrip("%"))
            mem = _parse_size(str(r.get("MemUsage", "0B")).split("/")[0].strip())
        except ValueError:
            continue
        per[name]["cpu"].append(cpu)
        per[name]["mem"].append(mem)
    return {
        n: {"cpu_mean": statistics.fmean(v["cpu"]), "cpu_max": max(v["cpu"]), "mem_max_gb": max(v["mem"]) / 1e9}
        for n, v in per.items()
        if v["cpu"]
    }


def _parse_size(s: str) -> float:
    units = {
        "B": 1,
        "KiB": 1024,
        "MiB": 1024**2,
        "GiB": 1024**3,
        "TiB": 1024**4,
        "kB": 1e3,
        "KB": 1e3,
        "MB": 1e6,
        "GB": 1e9,
        "TB": 1e12,
    }
    for unit in sorted(units, key=len, reverse=True):
        if s.endswith(unit):
            return float(s[: -len(unit)]) * units[unit]
    return float(s or 0)


# --- report ---------------------------------------------------------------------------


def fmt(v, digits=2, unit="") -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{digits}f}{unit}"
    return f"{v}{unit}"


def cmd_report(args) -> int:
    run = Path(args.run_dir)
    meta = json.loads((run / "run.json").read_text()) if (run / "run.json").is_file() else {}
    settings = meta.get("settings", {})
    lines = [f"# Handheld User Documentation Assistant benchmark — {meta.get('started', '')}", ""]
    lines += [
        "Benchmark and evaluation report (`make benchmark`). Latency targets assume INT4 LLMs on the GPU or NPU;",
        "CPU and INT8 results are **recorded, not gated** (see docs/user-guide/benchmarks.md).",
        "",
    ]
    lines += ["## Setup", "", "| Item | Value |", "|---|---|"]
    lines.append(f"| Host | {meta.get('host', 'n/a')} |")
    lines.append(f"| CPU | {meta.get('cpu', 'n/a')} |")
    lines.append(f"| Profile | {settings.get('profile', 'n/a')} |")
    for stage in ("embedding", "reranker", "llm"):
        lines.append(
            f"| {stage} | `{settings.get('models', {}).get(stage, 'n/a')}` · "
            f"{settings.get('devices', {}).get(stage, 'n/a')} |"
        )
    lines.append(f"| Answer language | {settings.get('language', 'n/a')} |")
    lines.append(f"| MIN_RELEVANCE | {settings.get('min_relevance', 'n/a')} |")
    docs = ", ".join("{} ({} p.)".format(d["name"], d["pages"]) for d in meta.get("documents", [])) or "none"
    lines.append(f"| Documents | {docs} |")
    lines.append(f"| Scenarios | {', '.join(meta.get('scenarios', []))} |")
    lines.append("| Hardware report | `hardware_report.log` (`tools/hardware_report.sh`) |")
    lines.append("")

    answers = load_jsonl(run / "ask" / "answers.jsonl")
    if answers:
        ok = [a for a in answers if not a["error"]]
        m = lambda key: [a["metrics"].get(key) for a in ok if a["metrics"].get(key) is not None]  # noqa: E731
        ev = evaluate(answers, settings.get("min_relevance"))
        lines += [
            "## Answer quality and latency (ask scenario)",
            "",
            f"{len(answers)} questions ({ev['n_in_corpus']} in-corpus, {ev['n_ooc']} out-of-corpus, "
            f"{ev['n_errors']} errors). Ground truth: `eval/questions.jsonl`.",
            "",
            "| Metric | Value | Target |",
            "|---|---|---|",
        ]
        lines.append(f"| Page hit@{ev['k']} (reranked sources) | {fmt(ev['hit_at_k'])} | ≥ 0.85 (EN) |")
        lines.append(f"| MRR@{ev['k']} | {fmt(ev['mrr_at_k'])} | ≥ 0.70 |")
        lines.append(
            f"| Time to first token p50 / p95 (incl. retrieval + rerank) | "
            f"{fmt(_s(pct(m('ttft_ms'), 0.5)))} / {fmt(_s(pct(m('ttft_ms'), 0.95)))} s | "
            "GPU p50 ≤ 2 s, NPU p50 ≤ 4 s (INT4) |"
        )
        lines.append(
            f"| Decode rate mean (TPOT p50) | {fmt(_mean(m('tokens_per_s')), 1)} tokens/s "
            f"({fmt(pct(m('tpot_ms'), 0.5), 0)} ms) | GPU ≥ 16, NPU ≥ 10 tokens/s (INT4) |"
        )
        lines.append(
            f"| End-to-end p50 / p95 | {fmt(_s(pct(m('e2e_ms'), 0.5)))} / "
            f"{fmt(_s(pct(m('e2e_ms'), 0.95)))} s | p50 ≤ 18 s (GPU) |"
        )
        lines.append(f"| Page-level citation precision | {fmt(ev['citation_precision_page'])} | ≥ 0.90 |")
        lines.append(f"| Citation recall (gold pages cited ÷ gold pages) | {fmt(ev['citation_recall'])} | ≥ 0.70 |")
        lines.append(
            f"| Out-of-corpus refusal / false refusal | {fmt(ev['ooc_refusal'])} / "
            f"{fmt(ev['false_refusal'])} | ≥ 0.90 / ≤ 0.05 |"
        )
        lines.append(f"| Steps without a citation | {ev['uncited_steps']} of {ev['steps']} | 0 |")
        methods = sorted({a["metrics"].get("token_count_method") for a in ok if a["metrics"].get("token_count_method")})
        lines += [
            "",
            f"Token counts: {', '.join(methods) or 'n/a'} (stream chunks counted with the model tokenizer).",
            "",
        ]
        lines += [
            "### MIN_RELEVANCE calibration",
            "",
            "Share refused if the grounding threshold were set to each value (top reranker score below it).",
            "",
            "| threshold | out-of-corpus refused | in-corpus refused | in-corpus hits lost |",
            "|---|---|---|---|",
        ]
        for c in ev["calibration"]:
            mark = " ← current" if settings.get("min_relevance") == c["threshold"] else ""
            lines.append(
                f"| {c['threshold']}{mark} | {fmt(c['ooc_refused'])} | "
                f"{fmt(c['in_corpus_refused_by_threshold'])} | {fmt(c['in_corpus_hit_lost'])} |"
            )
        lines += [
            "",
            "### Per question",
            "",
            "| id | type | result | gold pages | retrieved pages (score) | cited | e2e s |",
            "|---|---|---|---|---|---|---|",
        ]
        for a in answers:
            result = "error" if a["error"] else ("grounded" if a["grounded"] else f"refused ({a['refusal_reason']})")
            gold = ", ".join(map(str, a["gold_pages"])) or "–"
            retr = (
                ", ".join(
                    f"{p} ({s:.2f})" if s is not None else str(p)
                    for d, p, s in a["retrieved"]
                    if d == a["gold_doc"] or not a["gold_doc"]
                )
                or "–"
            )
            cited = ", ".join(str(p) for _, p in a["cited"]) or "–"
            lines.append(
                f"| {a['id']} | {a['answer_type']} | {result} | {gold} | {retr} | {cited} | "
                f"{fmt(_s(a['metrics'].get('e2e_ms')), 1)} |"
            )
        lines.append("")

    lines += [
        "## Platform metrics per scenario window",
        "",
        "metrics-manager is the only collector (1 s). "
        "The JSONL of each window is kept in `<scenario>/metrics.jsonl`; "
        "run `make bench-venv`, then `.venv/bin/python tools/extract-metrics.py` / "
        "`tools/visualize-metrics.py` on it for CSV and charts.",
        "",
    ]
    lines += [
        "| Scenario | window s | rows | app KPI rows | CPU busy mean / max % | memory used max GB | package W mean |",
        "|---|---|---|---|---|---|---|",
    ]
    containers: dict[str, dict] = {}
    for scen in meta.get("scenarios", []):
        ps = platform_summary(load_jsonl(run / scen / "metrics.jsonl"))
        st = ps["stats"]
        power = next((v["mean"] for k, v in st.items() if "power" in k), None)
        lines.append(
            f"| {scen} | {ps['span_s']} | {ps['rows']} | {ps['app_kpi_rows']} | "
            f"{fmt(st.get('cpu_busy_pct', {}).get('mean'), 1)} / {fmt(st.get('cpu_busy_pct', {}).get('max'), 1)} | "
            f"{fmt(st.get('mem_used_gb', {}).get('max'))} | {fmt(power, 1)} |"
        )
        containers[scen] = docker_stats_summary(run / scen / "docker-stats.jsonl")
    lines += [
        "",
        "Package power is `n/a` when neither `intel_powerstat` nor the GPU plugin reports it (no RAPL in VMs).",
        "",
    ]
    lines += [
        "### Containers (`docker stats`, 5 s samples)",
        "",
        "| Scenario | container | CPU mean / max % | memory max GB |",
        "|---|---|---|---|",
    ]
    for scen, per in containers.items():
        for name, v in sorted(per.items()):
            lines.append(f"| {scen} | {name} | {v['cpu_mean']:.1f} / {v['cpu_max']:.1f} | {v['mem_max_gb']:.2f} |")
    lines += [
        "",
        "## Not measured by `make benchmark`",
        "",
        "Indexing rate and time to searchable (see Library `index_seconds` per document and the Benchmark page), "
        "per-stage retrieval latency, model switch time (Settings history), cold start, battery drain, "
        "thermal throttling and offline operation (`scripts/offline-capture.sh`).",
        "",
    ]
    (run / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {run / 'report.md'}")
    return 0


def _s(ms):
    return ms / 1000.0 if ms is not None else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("--base-url", required=True)
    a.add_argument("--questions", default="eval/questions.jsonl")
    a.add_argument("--lang", default="en", help="comma-separated question languages to include")
    a.add_argument("--limit", type=int)
    a.add_argument("--interval", type=float, default=0.0, help="pause between questions (s)")
    a.add_argument("--timeout", type=float, default=600.0)
    a.add_argument("--out", required=True)
    a.set_defaults(func=cmd_ask)
    r = sub.add_parser("report")
    r.add_argument("--run-dir", required=True)
    r.set_defaults(func=cmd_report)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
