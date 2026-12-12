#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Checks the `make up-hermes` stack through Hermes itself: both MCP servers answer with the expected tools,
# the stream-changing VSS tools are excluded, VSS has no summarize tools (it cannot summarize live RTSP),
# and over N rounds the containers log no exceptions and do not grow in memory. Needs the servers `vss` and
# `uav` registered in Hermes (hermes-skills/README.md).
#
#   ./scripts/smoke-test-hermes.sh [rounds, default 20]
set -euo pipefail

rounds=${1:-20}
containers="uav-gs-backend uav-gs-vss-nginx uav-gs-vss-mcp uav-gs-uav-mcp uav-gs-vss-pipeline-manager uav-gs-vss-video-search"
excluded="vss_add_stream vss_update_stream vss_remove_stream vss_index_video"

fail() { echo "[smoke] FAIL: $*" >&2; exit 1; }
mem_mib() { docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' $containers | awk '{split($2, a, /[A-Za-z]+/); print $1, ($2 ~ /GiB/ ? a[1] * 1024 : a[1])}'; }

command -v hermes >/dev/null || fail "hermes is not on PATH"
vss_tools=$(hermes mcp test vss) || fail "Hermes cannot reach the vss MCP server"
uav_tools=$(hermes mcp test uav) || fail "Hermes cannot reach the uav MCP server"

for tool in vss_search_video vss_list_streams vss_get_deployment_info; do
  grep -q "$tool" <<<"$vss_tools" || fail "$tool missing from the vss server"
done
for tool in uav_list_cameras uav_flight_summary; do
  grep -q "$tool" <<<"$uav_tools" || fail "$tool missing from the uav server"
done
! grep -qE 'vss_summarize_video|vss_get_video_summary_timeline' <<<"$vss_tools" \
  || fail "VSS lists summarize tools, but summarization is off for live RTSP"

config="${HERMES_HOME:-$HOME/.hermes}/config.yaml"
for tool in $excluded; do
  grep -q "$tool" "$config" || fail "$tool is not excluded in $config (hermes-skills/README.md)"
done

before=$(mem_mib)
for _ in $(seq "$rounds"); do
  hermes mcp test vss >/dev/null
  hermes mcp test uav >/dev/null
done
after=$(mem_mib)

for c in $containers; do
  ! docker logs "$c" 2>&1 | grep -qiE 'traceback|unhandled exception' || fail "$c logged an exception"
done
join <(echo "$before") <(echo "$after") | awk '{printf "[smoke] %-30s %6.0f -> %6.0f MiB\n", $1, $2, $3; if ($3 - $2 > 50) bad = 1} END {exit bad}' \
  || fail "a container grew by more than 50 MiB over $rounds rounds"
echo "[smoke] OK"
