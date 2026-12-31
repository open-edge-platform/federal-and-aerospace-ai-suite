# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Run report: which tests ran, their status, duration and reason, as HTML, JSON and Markdown (no extra dependencies)."""

import html
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from collections import Counter, OrderedDict
from pathlib import Path

STATUS_ORDER = ["failed", "error", "xpassed", "passed", "xfailed", "skipped"]
OFFLINE_TIERS = ("static", "docs", "skills", "unit", "package")  # make test: no stack, no devices
TIERS = (*OFFLINE_TIERS, "live", "customize", "e2e")


def _git(*args):
    try:
        out = subprocess.run(["git", *args], capture_output=True, text=True, timeout=10, cwd=Path(__file__).resolve().parent)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _short(text: str, limit: int = 600) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class ReportPlugin:
    """Collects one record per test and writes the report when the session ends."""

    def __init__(self, directory: Path, repo_root: Path, tree_info: dict):
        self.directory = directory
        self.repo_root = repo_root
        self.tree_info = tree_info
        self.records: "OrderedDict[str, dict]" = OrderedDict()
        self.started = time.time()
        self.args = []

    # ── collection ────────────────────────────────────────────────────────────

    def pytest_collection_finish(self, session):
        """After every plugin (conftest tier markers included) had its say about the collected items."""
        for item in session.items:
            marks = sorted({m.name for m in item.iter_markers()} - {"parametrize", "usefixtures", "filterwarnings"})
            doc = (getattr(item.obj, "__doc__", "") or "").strip().splitlines()
            self.records[item.nodeid] = {
                "id": item.nodeid,
                "file": item.nodeid.split("::")[0],
                "name": item.nodeid.split("::", 1)[1] if "::" in item.nodeid else item.nodeid,
                "tier": next((m for m in TIERS if item.nodeid.split("/", 1)[0] == m), ""),
                "markers": marks,
                "description": doc[0].strip() if doc else "",
                "status": "not run",
                "duration": 0.0,
                "reason": "",
            }

    # ── results ───────────────────────────────────────────────────────────────

    def pytest_runtest_logreport(self, report):
        record = self.records.get(report.nodeid)
        if record is None:
            return
        record["duration"] += getattr(report, "duration", 0.0)
        wasxfail = getattr(report, "wasxfail", None)
        if report.when == "call":
            if wasxfail is not None:
                record["status"] = "xfailed" if report.skipped else "xpassed"
                record["reason"] = str(wasxfail)
            elif report.failed:
                record["status"] = "failed"
                record["reason"] = _short(getattr(report, "longreprtext", "").strip().splitlines()[-1] if getattr(report, "longreprtext", "") else "", 400)
                record["detail"] = getattr(report, "longreprtext", "")[-3000:]
            elif report.passed:
                record["status"] = "passed"
            elif report.skipped:
                record["status"] = "skipped"
                record["reason"] = _skip_reason(report)
        elif report.when == "setup" and report.skipped:
            record["status"] = "skipped"
            record["reason"] = _skip_reason(report)
        elif report.when in ("setup", "teardown") and report.failed:
            record["status"] = "error"
            record["reason"] = _short(f"{report.when}: " + (getattr(report, "longreprtext", "").strip().splitlines() or [""])[-1], 400)
            record["detail"] = getattr(report, "longreprtext", "")[-3000:]

    # ── output ────────────────────────────────────────────────────────────────

    def pytest_sessionfinish(self, session, exitstatus):
        for record in self.records.values():
            if record["status"] == "not run":
                record["status"] = "skipped"
                record["reason"] = record["reason"] or "not run (deselected or session interrupted)"
        self.directory.mkdir(parents=True, exist_ok=True)
        data = self._document(exitstatus)
        (self.directory / "report.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        (self.directory / "report.md").write_text(self._markdown(data), encoding="utf-8")
        (self.directory / "report.html").write_text(self._html(data), encoding="utf-8")
        latest = self.directory.parent / "latest"
        try:
            if latest.is_symlink() or latest.exists():
                latest.unlink()
            latest.symlink_to(self.directory.name)
        except OSError:
            pass
        self.written = self.directory

    def pytest_terminal_summary(self, terminalreporter):
        if hasattr(self, "written"):
            terminalreporter.write_sep("-", "uav-tests report")
            terminalreporter.write_line(f"HTML : {self.written / 'report.html'}")
            terminalreporter.write_line(f"JSON : {self.written / 'report.json'}")
            terminalreporter.write_line(f"Text : {self.written / 'report.md'}")

    def _document(self, exitstatus):
        records = list(self.records.values())
        counts = Counter(r["status"] for r in records)
        tiers = {}
        for record in records:
            tier = tiers.setdefault(record["tier"] or "other", Counter())
            tier[record["status"]] += 1
        return {
            "title": "UAV applications test report",
            "result": "PASSED" if not (counts["failed"] or counts["error"]) else "FAILED",
            "exit_status": int(exitstatus),
            "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started)),
            "duration_seconds": round(time.time() - self.started, 2),
            "environment": self.environment(),
            "totals": {"tests": len(records), **{s: counts.get(s, 0) for s in STATUS_ORDER}},
            "by_tier": {t: dict(c) for t, c in tiers.items()},
            "tests": records,
        }

    def environment(self):
        return {
            "tree_under_test": str(self.repo_root),
            "git_commit": _git("-C", str(self.repo_root), "rev-parse", "--short", "HEAD"),
            "git_branch": _git("-C", str(self.repo_root), "rev-parse", "--abbrev-ref", "HEAD"),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "command": " ".join(self.args or sys.argv),
            **self.tree_info,
        }

    # ── renderers ─────────────────────────────────────────────────────────────

    def _markdown(self, data):
        t = data["totals"]
        lines = [
            f"# {data['title']}",
            "",
            f"**Result: {data['result']}** — {t['tests']} tests in {data['duration_seconds']} s ({data['started']})",
            "",
            "| passed | failed | error | skipped | xfailed | xpassed |",
            "|---|---|---|---|---|---|",
            f"| {t['passed']} | {t['failed']} | {t['error']} | {t['skipped']} | {t['xfailed']} | {t['xpassed']} |",
            "",
            "## Environment",
            "",
        ]
        lines += [f"- **{k}**: {v}" for k, v in data["environment"].items() if v != ""]
        lines += ["", "## By tier", "", "| tier | passed | failed | error | skipped |", "|---|---|---|---|---|"]
        for tier, c in data["by_tier"].items():
            lines.append(f"| {tier} | {c.get('passed', 0)} | {c.get('failed', 0)} | {c.get('error', 0)} | {c.get('skipped', 0)} |")
        problems = [r for r in data["tests"] if r["status"] in ("failed", "error", "xpassed")]
        lines += ["", f"## Failures ({len(problems)})", ""]
        lines += [f"- `{r['id']}` — {r['reason']}" for r in problems] or ["None."]
        skipped = Counter(r["reason"] for r in data["tests"] if r["status"] == "skipped")
        lines += ["", "## Skipped, by reason", ""]
        lines += [f"- {n} × {reason}" for reason, n in skipped.most_common()] or ["None."]
        return "\n".join(lines) + "\n"

    def _html(self, data):
        t = data["totals"]
        e = html.escape
        rows = []
        for r in sorted(data["tests"], key=lambda r: (STATUS_ORDER.index(r["status"]) if r["status"] in STATUS_ORDER else 9, r["id"])):
            detail = f"<details><summary>{e(r['reason'])}</summary><pre>{e(r.get('detail', ''))}</pre></details>" if r.get("detail") else e(r["reason"])
            rows.append(
                f"<tr class='{r['status']}' data-status='{r['status']}' data-tier='{e(r['tier'])}'>"
                f"<td><span class='badge {r['status']}'>{r['status']}</span></td><td>{e(r['tier'])}</td>"
                f"<td class='id'>{e(r['file'])}<br><b>{e(r['name'])}</b><div class='desc'>{e(r['description'])}</div></td>"
                f"<td>{r['duration']:.3f}</td><td>{detail}</td><td class='mk'>{e(', '.join(r['markers']))}</td></tr>"
            )
        tier_rows = "".join(
            f"<tr><td>{e(tier)}</td>" + "".join(f"<td>{c.get(s, 0)}</td>" for s in ("passed", "failed", "error", "skipped", "xfailed", "xpassed")) + "</tr>"
            for tier, c in data["by_tier"].items()
        )
        env_rows = "".join(f"<tr><td>{e(k)}</td><td>{e(str(v))}</td></tr>" for k, v in data["environment"].items() if v != "")
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(data["title"])}</title><style>
body{{font:14px system-ui,sans-serif;margin:24px;color:#1b1f24}}h1{{margin:0 0 4px}}table{{border-collapse:collapse;width:100%;margin:8px 0 24px}}
td,th{{border:1px solid #d0d7de;padding:5px 8px;vertical-align:top;text-align:left}}th{{background:#f6f8fa}}.cards{{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0}}
.card{{padding:10px 16px;border-radius:8px;color:#fff;min-width:90px}}.card b{{font-size:22px;display:block}}
.passed{{--c:#1a7f37}}.failed,.error{{--c:#cf222e}}.skipped{{--c:#8c959f}}.xfailed{{--c:#bf8700}}.xpassed{{--c:#9a6700}}.tests{{--c:#0969da}}
.card,.badge{{background:var(--c)}}.badge{{color:#fff;padding:2px 8px;border-radius:10px;font-size:12px}}tr.failed td,tr.error td{{background:#fff5f5}}
.id{{font-family:ui-monospace,monospace;font-size:12px}}.desc{{font:12px system-ui;color:#57606a}}.mk{{font-size:11px;color:#57606a}}pre{{white-space:pre-wrap;font-size:12px}}
button{{margin:2px;padding:4px 10px;border:1px solid #d0d7de;border-radius:6px;background:#fff;cursor:pointer}}button.on{{background:#0969da;color:#fff}}
</style></head><body>
<h1>{e(data["title"])}</h1><div><b>{data["result"]}</b> — {t["tests"]} tests, {data["duration_seconds"]} s, started {e(data["started"])}</div>
<div class="cards"><div class="card tests"><b>{t["tests"]}</b>tests</div><div class="card passed"><b>{t["passed"]}</b>passed</div>
<div class="card failed"><b>{t["failed"] + t["error"]}</b>failed</div><div class="card skipped"><b>{t["skipped"]}</b>skipped</div>
<div class="card xfailed"><b>{t["xfailed"]}</b>xfailed</div></div>
<h2>By tier</h2><table><tr><th>tier</th><th>passed</th><th>failed</th><th>error</th><th>skipped</th><th>xfailed</th><th>xpassed</th></tr>{tier_rows}</table>
<h2>Environment</h2><table>{env_rows}</table>
<h2>Tests</h2><div id="f">{"".join(f"<button data-s='{s}' class='on'>{s}</button>" for s in STATUS_ORDER)}</div>
<table id="t"><tr><th>status</th><th>tier</th><th>test</th><th>seconds</th><th>reason / failure</th><th>markers</th></tr>{"".join(rows)}</table>
<script>const on=new Set({json.dumps(STATUS_ORDER)});document.querySelectorAll('#f button').forEach(b=>b.onclick=()=>{{const s=b.dataset.s;
on.has(s)?on.delete(s):on.add(s);b.classList.toggle('on');document.querySelectorAll('#t tr[data-status]').forEach(r=>r.style.display=on.has(r.dataset.status)?'':'none')}});</script>
</body></html>"""


def _skip_reason(report):
    longrepr = report.longrepr
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2]).replace("Skipped: ", "")
    return _short(str(longrepr), 300)


def default_directory(base: Path, tiers: str) -> Path:
    override = os.environ.get("UAV_TESTS_REPORT_DIR")
    return Path(override) if override else base / f"{tiers}-{time.strftime('%Y%m%d-%H%M%S')}"


def prune(base: Path, keep: int) -> None:
    """Delete all but the newest `keep` run folders below base (the `latest` link and other files stay)."""
    if keep <= 0 or not base.is_dir():
        return
    runs = sorted((p for p in base.iterdir() if p.is_dir() and not p.is_symlink() and (p / "report.json").is_file()), key=lambda p: p.stat().st_mtime)
    for old in runs[: max(0, len(runs) - keep + 1)]:
        shutil.rmtree(old, ignore_errors=True)
