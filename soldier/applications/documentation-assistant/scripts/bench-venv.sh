#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# `make bench-venv` (optional): .venv with the pinned tools/requirements.txt for
# tools/extract-metrics.py and tools/visualize-metrics.py. The app itself does not use it.
. "$(dirname "$0")/lib.sh"

VENV_DIR="$APP_DIR/.venv"
VENV_REQUIREMENTS="$APP_DIR/tools/requirements.txt"

stamp="$VENV_DIR/.requirements.sha256"
want="$(sha256sum "$VENV_REQUIREMENTS" | cut -d' ' -f1)"
if [[ -x "$VENV_DIR/bin/python" && -f "$stamp" && "$(cat "$stamp")" == "$want" ]]; then
  log "Python venv present ($VENV_DIR)"
  exit 0
fi
python3 -c 'import ensurepip' 2>/dev/null \
  || die "python3 cannot create a venv: install python3-venv (sudo apt-get install python3-venv)"
log "creating the Python venv for tools/extract-metrics.py and tools/visualize-metrics.py"
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/python" -m pip install -q --disable-pip-version-check -r "$VENV_REQUIREMENTS"
echo "$want" > "$stamp"
log "done: $VENV_DIR"
