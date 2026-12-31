# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Federal Aerospace packaging — orchestration only.
#
# Component-specific staging logic lives in each component's own Makefile.
# This Makefile is the single source of truth for local and CI builds.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := all

# --- Configuration -----------------------------------------------------------

DIST_DIR  ?= dist
BUILD_DIR ?= build
ROOT      := $(abspath .)

# Source directories for each packaged component.
HANDHELD_SRC := handheld-multi-modal
DTD_SRC      := deterministic-threat-detection
UAVSDK_SRC   := uav-mission-compute-sdk
UAVVA_SRC    := uav-vision-analytics
UAVGS_SRC    := uav-ground-station
DOCASSIST_SRC := soldier/applications/documentation-assistant

# Output archives.
HANDHELD_ZIP := $(DIST_DIR)/handheld-multi-modal.zip
DTD_ZIP      := $(DIST_DIR)/deterministic-threat-detection.zip
UAV_ZIP      := $(DIST_DIR)/uav-mission-apps.zip
DOCASSIST_ZIP := $(DIST_DIR)/documentation-assistant.zip
SOLUTION_ZIP := $(DIST_DIR)/federal-and-aerospace-ai-suite.zip

# --- Public targets ----------------------------------------------------------

.PHONY: all
all: handheld-multi-modal deterministic-threat-detection uav-mission-apps documentation-assistant federal-and-aerospace-ai-suite ## Build every component ZIP

.PHONY: handheld-multi-modal
handheld-multi-modal: $(HANDHELD_ZIP) ## Build handheld-multi-modal.zip

.PHONY: deterministic-threat-detection
deterministic-threat-detection: $(DTD_ZIP) ## Build deterministic-threat-detection.zip

.PHONY: uav-mission-apps
uav-mission-apps: $(UAV_ZIP) ## Build uav-mission-apps.zip (uav-mission-compute-sdk + uav-vision-analytics + uav-ground-station)

.PHONY: documentation-assistant
documentation-assistant: $(DOCASSIST_ZIP) ## Build documentation-assistant.zip (soldier/applications/documentation-assistant)

.PHONY: federal-and-aerospace-ai-suite
federal-and-aerospace-ai-suite: $(SOLUTION_ZIP) ## Build federal-and-aerospace-ai-suite.zip with the entire solution

.PHONY: clean
clean: ## Remove build and dist directories
	rm -rf "$(BUILD_DIR)" "$(DIST_DIR)"

.PHONY: help
help: ## Show this help
	@awk 'BEGIN{FS=":.*##"} /^[a-zA-Z_-]+:.*##/ {printf "  %-32s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# --- Simple component ZIPs (just zip the source directory) -------------------

# Generated per-device files (models, history, TLS keys, detected settings) are
# excluded so a ZIP built on a deployed checkout never ships device state.
HANDHELD_EXCLUDES := 'handheld-multi-modal/data/*' 'handheld-multi-modal/datasets/*' \
	'handheld-multi-modal/config/tls/*' 'handheld-multi-modal/config/devices.yaml' \
	'handheld-multi-modal/config/mediamtx.yml' 'handheld-multi-modal/docs/application/*' \
	'handheld-multi-modal/.env' 'handheld-multi-modal/.demo-assets.lock'

$(HANDHELD_ZIP): $(shell find $(HANDHELD_SRC) -type f 2>/dev/null)
	@mkdir -p "$(DIST_DIR)"
	@rm -f "$@"
	zip -rq "$@" "$(HANDHELD_SRC)" -x $(HANDHELD_EXCLUDES)
	@echo "Archive ready: $@"

$(DTD_ZIP): $(shell find $(DTD_SRC) -type f 2>/dev/null)
	@mkdir -p "$(DIST_DIR)"
	@rm -f "$@"
	zip -rq "$@" "$(DTD_SRC)"
	@echo "Archive ready: $@"

# The test suite of uav-vision-analytics (tests/, with its virtual environment and reports) is for developers and CI:
# it stays in the repository and is left out of the ZIPs.
# Device state of a deployed checkout (.env, generated TLS keys, models, venv, caches) is left out as well.
UAV_EXCLUDES := '$(UAVVA_SRC)/tests/*' \
	'$(UAVVA_SRC)/.env' '$(UAVGS_SRC)/.env' '$(UAVVA_SRC)/configs/nginx/ssl/*' \
	'$(UAVVA_SRC)/resources/venv/*' '$(UAVVA_SRC)/resources/models/*' '$(UAVVA_SRC)/resources/ov_models/*' '$(UAVVA_SRC)/resources/logs/*' \
	'$(UAVVA_SRC)/.cache/*' '$(UAVVA_SRC)/benchmark/results/*' '$(UAVVA_SRC)/.model_download_logs/*' \
	'*/__pycache__/*' '*.pyc' '*/.pytest_cache/*' '*/.ruff_cache/*' '*/.coverage'

# The same exclusions for the rsync staging of the full-solution ZIP.
UAV_RSYNC_EXCLUDES := --exclude='/$(UAVVA_SRC)/tests' --exclude='/$(UAVVA_SRC)/.env' --exclude='/$(UAVGS_SRC)/.env' \
	--exclude='/$(UAVVA_SRC)/configs/nginx/ssl/*' --exclude='/$(UAVVA_SRC)/resources/venv' --exclude='/$(UAVVA_SRC)/resources/models/*' \
	--exclude='/$(UAVVA_SRC)/resources/ov_models/*' --exclude='/$(UAVVA_SRC)/resources/logs' --exclude='/$(UAVVA_SRC)/.cache' --exclude='/$(UAVVA_SRC)/benchmark/results/*' \
	--exclude='/$(UAVVA_SRC)/.model_download_logs' --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache' --exclude='.ruff_cache'

# The same folders pruned from the dependency scan (a deployed checkout holds a venv and models).
UAV_PRUNE := \( -path '$(UAVVA_SRC)/tests' -o -path '$(UAVVA_SRC)/resources/venv' -o -path '$(UAVVA_SRC)/resources/models' \
	-o -path '$(UAVVA_SRC)/resources/ov_models' -o -path '$(UAVVA_SRC)/resources/logs' -o -path '$(UAVVA_SRC)/.cache' -o -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \) -prune

$(UAV_ZIP): $(shell find $(UAVSDK_SRC) $(UAVVA_SRC) $(UAVGS_SRC) $(UAV_PRUNE) -o -type f -print 2>/dev/null)
	@mkdir -p "$(DIST_DIR)"
	@rm -f "$@"
	zip -rq "$@" "$(UAVSDK_SRC)" "$(UAVVA_SRC)" "$(UAVGS_SRC)" -x $(UAV_EXCLUDES)
	@echo "Archive ready: $@"

# The documentation assistant lives under soldier/applications/ but is zipped as a
# top-level documentation-assistant/ folder, like the other apps. Runtime data
# (models, library, database, reports), .env and local build/test output are excluded.
DOCASSIST_EXCLUDED := data reports .env ui/node_modules ui/dist ui/test-results backend/.venv .venv
DOCASSIST_CACHES   := __pycache__ .pytest_cache .ruff_cache
DOCASSIST_EXCLUDES := $(foreach p,$(DOCASSIST_EXCLUDED),'documentation-assistant/$(p)' 'documentation-assistant/$(p)/*') \
	$(foreach c,$(DOCASSIST_CACHES),'documentation-assistant/*$(c)/*')

$(DOCASSIST_ZIP): $(shell find $(DOCASSIST_SRC) \( -path '$(DOCASSIST_SRC)/data' -o -path '*/node_modules' \) -prune \
		-o -type f -print 2>/dev/null)
	@mkdir -p "$(DIST_DIR)"
	@rm -f "$@"
	cd "$(dir $(DOCASSIST_SRC))" && zip -rq "$(abspath $@)" "$(notdir $(DOCASSIST_SRC))" -x $(DOCASSIST_EXCLUDES)
	@echo "Archive ready: $@"

# --- Full solution ZIP -------------------------------------------------------
#
# Bundles the entire federal-and-aerospace-ai-suite tree.

SOLUTION_STAGE := $(BUILD_DIR)/federal-and-aerospace-ai-suite

$(SOLUTION_ZIP): \
		$(shell find $(HANDHELD_SRC) $(DTD_SRC) $(UAVSDK_SRC) $(UAVVA_SRC) $(UAVGS_SRC) docs $(UAV_PRUNE) -o -type f -print 2>/dev/null) \
		$(shell find $(DOCASSIST_SRC) \( -path '$(DOCASSIST_SRC)/data' -o -path '*/node_modules' \) -prune \
			-o -type f -print 2>/dev/null) \
		README.md
	@echo ">> Staging federal-and-aerospace-ai-suite (full solution)"
	@rm -rf "$(SOLUTION_STAGE)"
	@mkdir -p "$(SOLUTION_STAGE)/federal-and-aerospace-ai-suite"
	rsync -a \
		--exclude='build' --exclude='dist' --exclude='.git' \
		--exclude='handheld-multi-modal/data' \
		--exclude='handheld-multi-modal/datasets' \
		--exclude='handheld-multi-modal/config/tls' \
		--exclude='handheld-multi-modal/config/devices.yaml' \
		--exclude='handheld-multi-modal/config/mediamtx.yml' \
		--exclude='handheld-multi-modal/docs/application' \
		--exclude='handheld-multi-modal/.env' \
		--exclude='handheld-multi-modal/.demo-assets.lock' \
		$(UAV_RSYNC_EXCLUDES) \
		$(foreach p,$(DOCASSIST_EXCLUDED),--exclude='/$(DOCASSIST_SRC)/$(p)') \
		$(foreach c,$(DOCASSIST_CACHES),--exclude='/$(DOCASSIST_SRC)/$(c)' --exclude='/$(DOCASSIST_SRC)/**/$(c)') \
		./ "$(SOLUTION_STAGE)/federal-and-aerospace-ai-suite/"
	@mkdir -p "$(DIST_DIR)"
	@rm -f "$@"
	cd "$(SOLUTION_STAGE)" && zip -rq "$(abspath $@)" federal-and-aerospace-ai-suite
	@echo "Archive ready: $@"
