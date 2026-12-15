# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Handheld User Documentation Assistant.
# Only `prereq`, `demo-prereq` and `bench-venv` use the network.
SHELL := /bin/bash
.DEFAULT_GOAL := help
S := scripts

# Options: make run EPHEMERAL=1 | make prereq EXTRA_MODELS=Intel/neural-chat-7b-v3-3
#          make check PREREQ_INJECT_FAIL=gpu,models | make benchmark SCENARIOS="idle ask" BENCH_LIMIT=10
export EPHEMERAL EXTRA_MODELS PREREQ_INJECT_FAIL SKIP_BUILD SKIP_SEED SKIP_WARMUP WARMUP_TIMEOUT DEMO_SOURCE_DIR SCENARIOS \
       BENCH_IDLE_S BENCH_LANG BENCH_LIMIT BENCH_INTERVAL

.PHONY: help prereq demo-prereq check run stop restart logs clean demo-clean benchmark bench-venv test test-backend test-ui test-ui-layout architecture

help: ## Show the targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  \033[1m%-14s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

prereq: ## (network, sudo once) host setup, .env, images, approved models + models.lock.json, launcher
	@$(S)/prereq.sh

demo-prereq: ## (network) download + verify the FAA demo handbooks, enable the Demo page
	@$(S)/demo-prereq.sh

check: ## Prerequisites report (same checks as the in-app page); no network
	@python3 $(S)/check.py
	@$(S)/provenance-check.sh

run: ## Start the app (core profile), wait for health, print the URL
	@$(S)/run.sh

stop: ## Stop the app (ephemeral mode: wipes the in-RAM library)
	@$(S)/stop.sh

restart: stop run ## Stop and start

logs: ## Follow the logs (no query or document text is logged)
	@. $(S)/lib.sh && load_env && compose logs -f --tail 100

clean: ## Remove data, models, .env, .venv, launcher and the locally built images
	@$(S)/clean.sh

demo-clean: ## Remove the demo handbooks and hide the Demo page
	@$(S)/demo-clean.sh

benchmark: ## Benchmark: hardware report, metrics windows, load driver, evaluation report
	@$(S)/benchmark.sh

bench-venv: ## (network, optional) .venv for tools/extract-metrics.py and visualize-metrics.py
	@$(S)/bench-venv.sh

architecture: ## Regenerate data/host/architecture.json
	@. $(S)/lib.sh && load_env && backend_cli architecture --out /host/architecture.json

test: test-backend test-ui ## Unit tests (backend pytest, UI vitest, eval set validation)
	@python3 tools/validate_eval.py eval/questions.jsonl eval/demo-questions.jsonl

test-backend:
	@test -x backend/.venv/bin/python || { echo "create backend/.venv first (see docs/user-guide/application-operations.md, Tests)"; exit 1; }
	@cd backend && .venv/bin/python -m pytest -q

test-ui:
	@test -d ui/node_modules || { echo "run npm ci in ui/ first (see docs/user-guide/application-operations.md, Tests)"; exit 1; }
	@cd ui && npm test --silent

test-ui-layout: ## (dev) UI layout checks at 1280x720, 1920x1080 and phones (Playwright; screenshots in ui/test-results/)
	@test -d ui/node_modules || { echo "run npm ci in ui/ first (see docs/user-guide/application-operations.md, Tests)"; exit 1; }
	@cd ui && npx playwright install chromium && npm run test:layout --silent
