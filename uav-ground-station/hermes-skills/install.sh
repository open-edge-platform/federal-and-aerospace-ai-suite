#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Install the UAV mission footage skill on the Hermes host, keep the agent from changing the cameras the
# ground station manages, then restart the Hermes gateway so the skill loads.
#
#   ./install.sh                 # install and restart the gateway
#   ./install.sh --no-restart    # install only
#   ./install.sh --exclusive     # first move every existing skill out of $HERMES_HOME/skills, so only this
#                                # one remains (do not use on a host that also runs another agent's skills)
#
# Env: HERMES_HOME (default ~/.hermes), HERMES_SKILLS_DIR (default $HERMES_HOME/skills/uav).
# Run it after registering the `vss` and `uav` MCP servers (README.md, step 3).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
HERMES_SKILLS_DIR="${HERMES_SKILLS_DIR:-$HERMES_HOME/skills/uav}"
SKILL=uav-mission-footage
EXCLUDED_VSS_TOOLS="vss_add_stream, vss_update_stream, vss_remove_stream, vss_index_video"

restart=1
exclusive=0
for arg in "$@"; do
  case "$arg" in
    --no-restart) restart=0 ;;
    --exclusive) exclusive=1 ;;
    *) echo "usage: $0 [--no-restart] [--exclusive]" >&2; exit 2 ;;
  esac
done

command -v hermes >/dev/null || { echo "hermes is not on PATH (try: export PATH=\"\$HOME/.local/bin:\$PATH\")" >&2; exit 1; }
mkdir -p "$HERMES_SKILLS_DIR"

# Hermes loads every SKILL.md under $HERMES_HOME/skills, including the bundled ones, and they compete for the
# model's attention. --exclusive moves them aside (never deletes) before installing.
if (( exclusive )); then
  root="$HERMES_HOME/skills"
  backup="$HERMES_HOME/skills.removed.$(date +%Y%m%d%H%M%S)"
  mapfile -d '' found < <(find -L "$root" -mindepth 1 -name '.*' -prune -o -name SKILL.md -print0 2>/dev/null | sort -z)
  moved=0
  for skill_md in "${found[@]}"; do
    unit="$(dirname "$skill_md")"
    p="$unit"
    while [[ "$p" != "$root" && "$p" != / ]]; do
      if [[ -L "$p" ]]; then unit="$p"; fi
      p="$(dirname "$p")"
    done
    [[ "$unit" != "$root" ]] || continue
    [[ -e "$unit" || -L "$unit" ]] || continue   # already moved with a parent
    rel="${unit#"$root"/}"
    mkdir -p "$backup/$(dirname "$rel")"
    mv "$unit" "$backup/$rel"
    moved=$((moved + 1))
  done
  (( moved == 0 )) || echo "Moved $moved existing skill(s) from $root to $backup"
  mkdir -p "$HERMES_SKILLS_DIR"
fi

rm -rf "${HERMES_SKILLS_DIR:?}/$SKILL"
cp -r "$SRC_DIR/$SKILL" "$HERMES_SKILLS_DIR/"
echo "Installed skill $SKILL to $HERMES_SKILLS_DIR/$SKILL"

# The ground station registers and reconciles its own cameras in VSS; the agent must not change them.
if grep -qE '^  vss:' "$HERMES_HOME/config.yaml" 2>/dev/null; then
  hermes config set mcp_servers.vss.tools.exclude "[$EXCLUDED_VSS_TOOLS]" >/dev/null
  echo "Excluded from the vss server: $EXCLUDED_VSS_TOOLS"
else
  echo "The vss MCP server is not registered in $HERMES_HOME/config.yaml; register it (README.md, step 3) and run this again." >&2
  exit 1
fi

if (( restart )); then
  if hermes gateway restart >/dev/null 2>&1; then
    echo "Hermes gateway restarted. Start a new session to use the skill."
  else
    echo "The Hermes gateway is not running; the skill loads the next time it starts."
  fi
else
  echo "Skipped restart. Run 'hermes gateway restart' to load the changes."
fi
