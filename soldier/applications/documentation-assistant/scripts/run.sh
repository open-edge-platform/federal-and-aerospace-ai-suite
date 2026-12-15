#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# `make run`: starts the core profile offline (no pulls, no builds), waits for health and
# prints the URL. EPHEMERAL=1 keeps originals and the app database in RAM only.
. "$(dirname "$0")/lib.sh"
[[ -f "$ENV_FILE" ]] || die ".env not found: run make prereq first"
load_env
python3 "$APP_DIR/scripts/check.py" >/dev/null || die "prerequisites not met: run make check for details"
port="${HTTP_PORT:-8090}"
if [[ -z "$(compose ps -q --status running nginx 2>/dev/null)" ]] && ! python3 - "${BIND_ADDRESS:-127.0.0.1}" "$port" <<'EOF'
import socket, sys
s = socket.socket()
try:
    s.bind((sys.argv[1], int(sys.argv[2])))
except OSError:
    sys.exit(1)
EOF
then
  die "port ${BIND_ADDRESS:-127.0.0.1}:$port is already in use by another service: set HTTP_PORT in .env"
fi
# Concurrent NPU workloads from another container fault the NPU (MMU fault + device reset).
npu_users="$(docker ps -q | xargs -r docker inspect --format \
  '{{.Name}} {{index .Config.Labels "com.docker.compose.project"}} {{range .HostConfig.Devices}}{{.PathOnHost}} {{end}}' \
  | awk '$2 != "doc-assistant" && / \/dev\/accel/ {sub("^/", "", $1); print $1}' | paste -sd, -)"
if [[ -n "$npu_users" ]]; then
  for stage in LLM EMBEDDING RERANKER; do
    var="DEFAULT_${stage}_DEVICE"
    if [[ "${!var:-}" == "NPU" ]]; then
      if has_intel_gpu; then export "$var=GPU"; else export "$var=CPU"; fi
      warn "NPU is in use by $npu_users: ${stage,,} default moved to ${!var} for this run"
    fi
  done
fi
backend_cli architecture --out /host/architecture.json >/dev/null || warn "could not write architecture.json"
# chatqna reads its config at start; render it now so it doesn't come up with stale devices.
backend_cli render-config >/dev/null || warn "could not render the chatqna config"
log "starting (EPHEMERAL=${EPHEMERAL:-0}, LLM device default ${DEFAULT_LLM_DEVICE})"
# Created here, not by docker, so it is owned by APP_UID (installs from before the persistent index).
mkdir -p "$DATA_DIR/chatqna/index"
chmod 700 "$DATA_DIR/chatqna/index"
compose up -d --pull never --no-build --remove-orphans
url="http://${BIND_ADDRESS/0.0.0.0/localhost}:$port"
for _ in $(seq 1 60); do
  if curl -fs --noproxy '*' "$url/api/v1/health" >/dev/null 2>&1; then
    state="$(curl -fs --noproxy '*' "$url/api/v1/status" | python3 -c 'import json,sys; print(json.load(sys.stdin)["chatqna"])' 2>/dev/null || echo unknown)"
    log "up: $url  (chatqna: $state; models load in the background, the UI shows progress)"
    exit 0
  fi
  sleep 2
done
compose ps
die "backend did not become healthy; see: make logs"
