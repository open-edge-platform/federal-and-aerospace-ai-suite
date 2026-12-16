#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

if [ "$EUID" -ne 0 ]; then
  echo "Error: Please run this script with sudo or as root." >&2
  exit 1
fi

if [ $# -ne 1 ]; then
  echo "Usage: sudo $0 <address>" >&2
  echo "  address: Scenescape host or URL (https:// assumed if no scheme)" >&2
  exit 1
fi

TARGET_URL="$1"
[[ "$TARGET_URL" == *://* ]] || TARGET_URL="https://${TARGET_URL}"

if ! RESPONSE_HEADERS=$(curl -k -sSI "$TARGET_URL"); then
  echo "Error: Failed to fetch response headers from ${TARGET_URL}." >&2
  exit 1
fi

SERVER_DATE=$(printf '%s\n' "$RESPONSE_HEADERS" | grep -i "^date:" | sed -E 's/^[Dd]ate:[[:space:]]*//' | tr -d '\r' || true)

if [ -z "$SERVER_DATE" ]; then
  echo "Error: Could not retrieve Date header from ${TARGET_URL}" >&2
  exit 1
fi

SERVER_EPOCH=$(date -d "$SERVER_DATE" +%s)
LOCAL_EPOCH=$(date +%s)
TIME_DIFF=$((SERVER_EPOCH - LOCAL_EPOCH))
LOCAL_UTC=$(date -u -d "@${LOCAL_EPOCH}" '+%Y-%m-%d %H:%M:%S UTC')
SERVER_UTC=$(date -u -d "@${SERVER_EPOCH}" '+%Y-%m-%d %H:%M:%S UTC')
printf 'Server time (UTC): %s\n' "$SERVER_UTC"
printf 'Local time (UTC):  %s\n' "$LOCAL_UTC"
printf 'Time difference (server - local): %+d seconds\n' "$TIME_DIFF"

if date -s "$SERVER_DATE" >/dev/null; then
  echo "Success! System clock synchronized to: $(date)"
else
  echo "Error: Failed to set system clock." >&2
  exit 1
fi
