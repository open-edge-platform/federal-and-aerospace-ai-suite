#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Desktop launcher target: starts the app if it is not up (offline) and opens it full screen.
. "$(dirname "$0")/lib.sh"
load_env
url="http://127.0.0.1:${HTTP_PORT:-8090}/"
curl -fs --noproxy '*' --max-time 2 -o /dev/null "${url}api/v1/health" || "$APP_DIR/scripts/run.sh"

for browser in chromium chromium-browser google-chrome google-chrome-stable microsoft-edge; do
  if command -v "$browser" >/dev/null; then
    # Own profile, so --kiosk also applies when the browser is already open.
    exec "$browser" --kiosk --app="$url" --no-first-run --user-data-dir="$KIOSK_PROFILE"
  fi
done
command -v firefox >/dev/null && exec firefox --kiosk "$url"
exec xdg-open "$url"
