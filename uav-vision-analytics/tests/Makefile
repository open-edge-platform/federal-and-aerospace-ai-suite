# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Test suite of the UAV Vision Analytics + UAV Ground Station applications.
# Every run writes a report to reports/<tiers>-<time>/ (report.html, report.md, report.json, junit.xml);
# reports/latest points at the newest one. Pass pytest options with ARGS="-k camera -x".

SHELL := /bin/bash
HERE := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
VENV ?= $(HERE).venv
PY := $(VENV)/bin/python
PYTEST := $(PY) -m pytest

.DEFAULT_GOAL := help

.PHONY: help deps test test-static test-docs test-skills test-unit test-package test-live test-e2e test-all test-coverage report clean

help: ## Show the targets
	@awk 'BEGIN{FS=":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

$(VENV)/.installed: requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --upgrade pip
	$(VENV)/bin/pip install --quiet -r requirements.txt
	touch $@

deps: $(VENV)/.installed ## Create the virtual environment and install the test dependencies

test: deps ## Offline, under a minute, what a pull request runs: static + docs + skills + unit + package (needs make, zip, unzip)
	cd $(HERE) && $(PYTEST) static docs skills unit package $(ARGS)

test-static: deps ## Repository files only: layout, compose, ports, tags, pipeline contract, Makefiles
	cd $(HERE) && $(PYTEST) static $(ARGS)

test-docs: deps ## Guides against the code: links, make targets, snippets, REST examples, ports, tags
	cd $(HERE) && $(PYTEST) docs $(ARGS)

test-skills: deps ## Agent skills and the e2e script against the code: paths, rules, examples
	cd $(HERE) && $(PYTEST) skills $(ARGS)

test-unit: deps ## Code with fakes: camera parser, pipeline manager, overlay, ground-station backend
	cd $(HERE) && $(PYTEST) unit $(ARGS)

test-package: deps ## The ZIP of the guides: URL, download, contents, unzip, make init (builds the ZIP)
	cd $(HERE) && $(PYTEST) package $(ARGS)

test-live: deps ## Against the RUNNING stacks (make pymav-up; ground station make up-vss): REST, RTSP, MQTT, search, guide scenarios. Starts and stops cameras
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) live customize $(ARGS)

test-e2e: deps ## A fresh install as the guides say (builds models, replaces both stacks): init, model, deploy, pipeline, dashboard in a browser
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) e2e $(ARGS)

test-all: test test-live ## Everything except the fresh-install journey: make test, then make test-live

test-coverage: deps ## Line coverage of the Python code by the unit tests; HTML in reports/coverage
	cd $(HERE) && $(PYTEST) unit --cov=$(HERE)../scripts --cov=$(HERE)../gvapython --cov=$(HERE)../../uav-ground-station/backend \
	  --cov-config=$(HERE).coveragerc --cov-report=term-missing:skip-covered --cov-report=html:$(HERE)reports/coverage $(ARGS)

report: ## Print where the newest report is
	@ls -d $(HERE)reports/latest/ 2>/dev/null && echo "  report.html  report.md  report.json  junit.xml" || echo "no report yet: run make test"

clean: ## Remove reports and caches (keeps the virtual environment)
	rm -rf $(HERE)reports $(HERE).pytest_cache
	find $(HERE) -name __pycache__ -type d -prune -exec rm -rf {} +
