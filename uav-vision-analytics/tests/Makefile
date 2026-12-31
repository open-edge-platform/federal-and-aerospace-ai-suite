# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Test suite of UAV Vision Analytics and UAV Ground Station.
# Every run writes a report to reports/<tiers>-<time>/ (report.html, report.md, report.json, junit.xml);
# reports/latest points at the newest one. Pass pytest options with ARGS="-k camera -x".
# PROFILE=auto|light|full chooses which optional features the live and e2e tiers test (see README.md, Profiles).

SHELL := /bin/bash
HERE := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
VENV ?= $(HERE).venv
PY := $(VENV)/bin/python
PYTEST := $(PY) -m pytest

.DEFAULT_GOAL := help

ifdef PROFILE
export UAV_TEST_PROFILE := $(PROFILE)
endif

.PHONY: help deps lint fmt test test-static test-docs test-skills test-unit test-package test-live test-e2e test-all test-coverage report clean

help: ## Show this help
	@awk 'BEGIN{FS=":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

$(VENV)/.installed: requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --upgrade pip
	$(VENV)/bin/pip install --quiet -r requirements.txt
	touch $@

deps: $(VENV)/.installed ## Create the virtual environment and install the test dependencies

PY_PATHS := $(HERE)../scripts $(HERE)../gvapython $(HERE). $(HERE)../../uav-ground-station/backend
RUFF := $(VENV)/bin/ruff --config $(HERE)ruff.toml

lint: deps ## Check style: ruff (lint and format) on Python, shellcheck on shell scripts, actionlint on the UAV workflows
	$(RUFF) check $(PY_PATHS)
	$(RUFF) format --check $(PY_PATHS)
	$(VENV)/bin/shellcheck -S warning $$(find $(HERE).. $(HERE)../../uav-ground-station/scripts -name '*.sh' -not -path '*/venv/*' -not -path '*/.venv/*' -not -path '*/resources/*')
	$(VENV)/bin/actionlint $(HERE)../../.github/workflows/uav-*.yaml

fmt: deps ## Apply the automatic ruff fixes and formatting
	$(RUFF) check --fix $(PY_PATHS)
	$(RUFF) format $(PY_PATHS)

# Line coverage of the applications' Python code: make test COVERAGE=1, or make test-coverage (unit tier only).
COV_FLAGS := --cov=$(HERE)../scripts --cov=$(HERE)../gvapython --cov=$(HERE)../../uav-ground-station/backend --cov-config=$(HERE).coveragerc \
	--cov-report=term-missing:skip-covered --cov-report=html:$(HERE)reports/coverage --cov-report=xml:$(HERE)reports/coverage.xml

test: deps ## Run the offline tiers (static, docs, skills, unit, package), as pull requests do; COVERAGE=1 adds line coverage
	cd $(HERE) && $(PYTEST) static docs skills unit package $(if $(COVERAGE),$(COV_FLAGS)) $(ARGS)

test-static: deps ## Check repository files: layout, compose, ports, image tags, pipeline contract, Makefiles
	cd $(HERE) && $(PYTEST) static $(ARGS)

test-docs: deps ## Check the guides against the code: links, make targets, snippets, REST examples
	cd $(HERE) && $(PYTEST) docs $(ARGS)

test-skills: deps ## Check the agent skills and the e2e script against the code
	cd $(HERE) && $(PYTEST) skills $(ARGS)

test-unit: deps ## Run the unit tests of the VA scripts and the ground-station backend against fakes
	cd $(HERE) && $(PYTEST) unit $(ARGS)

test-package: deps ## Build the release ZIP and check its download URL, contents and make init
	cd $(HERE) && $(PYTEST) package $(ARGS)

test-live: deps ## Run the live and customize tiers against the running stacks (starts and stops pipelines)
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) live customize $(ARGS)

test-e2e: deps ## Run a fresh install as the guides describe (builds models, replaces both stacks)
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) e2e $(ARGS)

test-all: test test-live ## Run test, then test-live

test-coverage: deps ## Measure line coverage of the applications' Python code by the unit tests (HTML in reports/coverage)
	cd $(HERE) && $(PYTEST) unit $(COV_FLAGS) $(ARGS)

report: ## Print the folder of the newest report
	@ls -d $(HERE)reports/latest/ 2>/dev/null && echo "  report.html  report.md  report.json  junit.xml" || echo "no report yet: run make test"

clean: ## Remove reports and caches (keeps the virtual environment)
	rm -rf $(HERE)reports $(HERE).pytest_cache
	find $(HERE) -name __pycache__ -type d -prune -exec rm -rf {} +
