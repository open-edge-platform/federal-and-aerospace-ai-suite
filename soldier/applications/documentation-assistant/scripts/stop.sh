#!/usr/bin/env bash
# `make stop`: stops and removes the containers. In ephemeral mode this wipes the
# in-RAM originals and database.
. "$(dirname "$0")/lib.sh"
load_env
compose --profile bench down --remove-orphans
log "stopped"
