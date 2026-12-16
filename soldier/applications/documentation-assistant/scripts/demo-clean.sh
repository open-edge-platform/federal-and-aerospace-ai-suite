#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# `make demo-clean`: removes the demo manuals and the marker (the Demo page hides).
# Demo documents already loaded into the library stay until deleted there or purged.
. "$(dirname "$0")/lib.sh"
load_env
# Empty the directory but keep it: the running backend bind-mounts it, and a recreated
# directory would not be visible in the container until the next `make run`.
mkdir -p "$DATA_DIR/demo"
shopt -s dotglob nullglob
rm_data "$DATA_DIR/demo"/*
log "demo corpus removed"
