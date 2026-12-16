#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# `make benchmark`: benchmark and evaluation report on the running app.
#
# Per scenario it records a metrics window: truncate the metrics-manager JSONL -> run the
# load -> copy the JSONL, while sampling `docker stats`.
# metrics-manager stays the only collector; app KPIs arrive in the same JSONL.
#
#   SCENARIOS    space-separated, default "idle ask"
#                  idle  app running, models loaded, no requests
#                  ask   ground-truth questions through /api/v1/ask
#   BENCH_IDLE_S     idle window length (default 60)
#   BENCH_LANG       question languages for ask (default en; "en,pl" adds the cross-lingual set)
#   BENCH_LIMIT      max questions (default all that match the loaded documents)
#   BENCH_INTERVAL   pause between questions in s (default 0)
#
# Output: reports/<UTC timestamp>/ with report.md, answers.jsonl (IDs and numbers, no text),
# per-scenario metrics.jsonl and docker-stats.jsonl, hardware_report.log.
. "$(dirname "$0")/lib.sh"
[[ -f "$ENV_FILE" ]] || die ".env not found: run make prereq first"
load_env

SCENARIOS="${SCENARIOS:-idle ask}"
url="http://${BIND_ADDRESS/0.0.0.0/localhost}:${HTTP_PORT:-8090}"
metrics_jsonl="$DATA_DIR/metrics/metrics.jsonl"
curl_api() { curl -fsS --noproxy '*' "$url$1"; }

curl_api /api/v1/health >/dev/null 2>&1 || die "the app is not running: make run"
[[ "$(curl_api /api/v1/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["chatqna"])')" == "ready" ]] \
  || die "chatqna-core is not ready yet (see the Prerequisites page)"
compose ps --status running --services | grep -qx metrics-manager || die "metrics-manager is not running"
[[ -f "$metrics_jsonl" ]] || die "no metrics JSONL at $metrics_jsonl (check config/metrics/telegraf.conf)"

run_dir="$APP_DIR/reports/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$run_dir"
log "benchmark run: $run_dir (scenarios: $SCENARIOS)"

hw="$APP_DIR/tools/hardware_report.sh"
if [[ -f "$hw" ]]; then
  bash "$hw" >"$run_dir/hardware_report.log" 2>&1 || warn "hardware_report.sh returned an error (see hardware_report.log)"
else
  { lscpu; free -h; uname -a; } >"$run_dir/hardware_report.log" 2>&1 || true
fi

curl_api /api/v1/settings >"$run_dir/settings.json"
curl_api /api/v1/documents >"$run_dir/documents.json"
python3 - "$run_dir" "$SCENARIOS" <<'PY'
import json, platform, subprocess, sys, time
run, scenarios = sys.argv[1], sys.argv[2].split()
settings = json.load(open(f"{run}/settings.json"))["settings"]
docs = [{"name": d["name"], "pages": d["pages"], "index_seconds": d.get("index_seconds")}
        for d in json.load(open(f"{run}/documents.json"))["documents"] if d["status"] == "indexed"]
cpu = next((l.split(":", 1)[1].strip() for l in subprocess.run(["lscpu"], capture_output=True, text=True).stdout.splitlines()
            if l.startswith("Model name")), platform.processor())
json.dump({"started": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "host": platform.node(), "cpu": cpu,
           "settings": settings, "documents": docs, "scenarios": scenarios}, open(f"{run}/run.json", "w"), indent=2)
PY
rm -f "$run_dir/documents.json"

stats_pid=""
start_window() {
  mkdir -p "$run_dir/$1"
  compose exec -T metrics-manager truncate --size 0 /data/metrics.jsonl
  ( while true; do
      # shellcheck disable=SC2046  # one argument per container id
      docker stats --no-stream --format '{{json .}}' $(compose ps -q) 2>/dev/null || true
      sleep 5
    done ) >"$run_dir/$1/docker-stats.jsonl" &
  stats_pid=$!
}
end_window() {
  sleep 2 # let the collector flush the last interval
  kill "$stats_pid" 2>/dev/null || true
  wait "$stats_pid" 2>/dev/null || true
  cp "$metrics_jsonl" "$run_dir/$1/metrics.jsonl"
}
trap '[[ -n "$stats_pid" ]] && kill "$stats_pid" 2>/dev/null || true' EXIT

for scenario in $SCENARIOS; do
  case "$scenario" in
    idle)
      log "scenario idle: ${BENCH_IDLE_S:-60} s without requests"
      start_window idle
      sleep "${BENCH_IDLE_S:-60}"
      end_window idle
      ;;
    ask)
      log "scenario ask: ground-truth questions (languages: ${BENCH_LANG:-en})"
      start_window ask
      args=(--base-url "$url" --questions "$APP_DIR/eval/questions.jsonl"
            --lang "${BENCH_LANG:-en}" --interval "${BENCH_INTERVAL:-0}" --out "$run_dir/ask/answers.jsonl")
      [[ -n "${BENCH_LIMIT:-}" ]] && args+=(--limit "$BENCH_LIMIT")
      python3 "$APP_DIR/tools/bench.py" ask "${args[@]}" || { end_window ask; die "ask scenario failed"; }
      end_window ask
      ;;
    *) die "unknown scenario '$scenario' (known: idle ask)" ;;
  esac
done

python3 "$APP_DIR/tools/bench.py" report --run-dir "$run_dir"
log "report: $run_dir/report.md"
