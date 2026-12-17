# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Developer commands:
#   make venv         create .venv-dev with the pip-installable tools
#   make tools        install all Python, Node.js, formatting and security tools locally
#   make start-dev-api install API dependencies to access the app via browser
#   make lint         run Ruff and Markdown lint checks
#   make fix-linter   apply Ruff's safe automatic fixes
#   make format-tools install/verify all formatter dependencies
#   make format       rewrite Python, JS, HTML, CSS, Markdown, shell, YAML and XML
#   make format-check verify formatting without rewriting files
#   make check-tools  install/verify local gitleaks, CodeQL and Trivy
#   make sast         bandit + shellcheck + gitleaks + codeql   (SDL417, SDL438)
#   make sca          pip-audit + trivy                         (SDL441)
#   make sdl          sast + sca
#   make test-unit    run all ROS-free tests
#   make test-unit-light run ROS-free tests with minimal dependencies
#   make test-unit-js run Node.js unit tests
# Every `sast`/`sca` target runs even if an earlier one finds issues, and the
# command exits non-zero if any of them did. Reports land in build/sast/; CodeQL
# also writes a human-readable HTML report beside each SARIF file.

PYTHON      ?= python3
VENV        ?= .venv-dev
BIN         := $(VENV)/bin
API_VENV     ?= .venv-api
API_BIN      := $(API_VENV)/bin
API_DEPS_STAMP := $(API_VENV)/.api-deps-installed
TEST_VENV   ?= .venv-test
TEST_BIN    := $(TEST_VENV)/bin
TEST_LIGHT_VENV ?= .venv-test-light
TEST_LIGHT_BIN := $(TEST_LIGHT_VENV)/bin
TOOLS_DIR   ?= .tools
NODE_VERSION ?= 26.13.1
GITLEAKS_VERSION ?= 8.30.1
CODEQL_VERSION ?= 2.27.6
CODEQL_PYTHON_QUERIES_VERSION ?= 1.9.2
CODEQL_JAVASCRIPT_QUERIES_VERSION ?= 2.5.2
TRIVY_VERSION ?= 0.76.2
REPORT_DIR  ?= build/sast
CODEQL_LANGS ?= python javascript-typescript
PY_SOURCES  := handheld scripts launch
PY_FORMAT_SOURCES := handheld scripts launch
BANDIT_CONFIG      := config/bandit.yaml
SHELLCHECK_FLAGS ?= --severity=warning
SH_SOURCES   = $(call tracked_sources,'*.sh')
XML_SOURCES = $(call tracked_sources,'*.xml')
SVG_SOURCES = $(call tracked_sources,'*.svg')
JSON_SOURCES = $(call tracked_sources,'*.json')
YAML_SOURCES = $(call tracked_sources,'*.yml' '*.yaml')
MARKDOWN_SOURCES = $(call tracked_sources,'*.md')
WEB_FORMAT_SOURCES = web/package.json web/index.html web/static/css web/static/js
DOC_FORMAT_SOURCES = README.md docs
NODE_MODULES = node_modules/.bin
SHFMT ?= $(BIN)/shfmt
NODE_ENV_DIR := $(TOOLS_DIR)/node-v$(NODE_VERSION)
NODE_BIN := $(NODE_ENV_DIR)/bin
NODEENV_STAMP := $(NODE_ENV_DIR)/.installed
NODE_PATH_PREFIX = PATH="$(NODE_BIN):$$PATH"
GITLEAKS := $(TOOLS_DIR)/gitleaks-$(GITLEAKS_VERSION)/gitleaks
CODEQL_HOME := $(TOOLS_DIR)/codeql-$(CODEQL_VERSION)
CODEQL := $(CODEQL_HOME)/codeql
CODEQL_CACHE := $(TOOLS_DIR)/codeql-cache
CODEQL_CACHE_ARG = --common-caches=$(abspath $(CODEQL_CACHE))
CODEQL_PACKS_STAMP := $(TOOLS_DIR)/codeql-packs-$(CODEQL_VERSION)-$(CODEQL_PYTHON_QUERIES_VERSION)-$(CODEQL_JAVASCRIPT_QUERIES_VERSION).installed
TRIVY := $(TOOLS_DIR)/trivy-$(TRIVY_VERSION)/trivy
tracked_sources = $(filter-out tests/%,$(wildcard $(shell git ls-files $(1))))

.DEFAULT_GOAL := help
.PHONY: help venv tools check-tools format-tools check-format-tools lint fix-linter format format-check sast sca sdl bandit shellcheck gitleaks codeql pip-audit trivy clean start-dev-api test-unit test-unit-light test-unit-js test-venv

help:
	@sed -n '4,19p' $(MAKEFILE_LIST) | sed 's/^# \{0,1\}//'

$(BIN)/bandit: requirements-dev.txt
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install --quiet --upgrade pip
	$(BIN)/python -m pip install --quiet -r requirements-dev.txt
	@touch $@

venv: $(BIN)/bandit

$(API_DEPS_STAMP): requirements-api.txt
	$(PYTHON) -m venv $(API_VENV)
	$(API_BIN)/python -m pip install --quiet -r requirements-api.txt
	@touch $@

start-dev-api: $(API_DEPS_STAMP)
	$(API_BIN)/python -m handheld.ui.api_server

test-venv:
	@test -x "$(TEST_BIN)/python" || $(PYTHON) -m venv "$(TEST_VENV)"

test-unit-js: $(NODEENV_STAMP)
	$(NODE_BIN)/node --test tests/test_*.mjs

test-unit: test-venv test-unit-js
	$(TEST_BIN)/python -m pip install --quiet -r requirements-test.txt
	QT_QPA_PLATFORM=offscreen PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(TEST_BIN)/python -m pytest tests

test-unit-light:
	@test -x "$(TEST_LIGHT_BIN)/python" || $(PYTHON) -m venv "$(TEST_LIGHT_VENV)"
	$(TEST_LIGHT_BIN)/python -m pip install --quiet -r requirements-test-light.txt
	QT_QPA_PLATFORM=offscreen PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(TEST_LIGHT_BIN)/python -m pytest tests -ra

$(NODEENV_STAMP): $(BIN)/bandit
	$(BIN)/nodeenv --force --node=$(NODE_VERSION) --prebuilt --isolate-npm $(NODE_ENV_DIR)
	@touch $@

$(GITLEAKS):
	@mkdir -p $(@D)
	@set -eu; archive=gitleaks_$(GITLEAKS_VERSION)_linux_x64.tar.gz; \
	  tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	  curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v$(GITLEAKS_VERSION)/$$archive" -o "$$tmp/$$archive"; \
	  curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v$(GITLEAKS_VERSION)/gitleaks_$(GITLEAKS_VERSION)_checksums.txt" -o "$$tmp/checksums"; \
	  (cd "$$tmp" && grep -F "  $$archive" checksums > expected && test -s expected && sha256sum -c expected); \
	  tar -xzf "$$tmp/$$archive" -C "$$tmp" gitleaks; \
	  install -m 0755 "$$tmp/gitleaks" "$@"

$(CODEQL):
	@mkdir -p $(TOOLS_DIR)
	@set -eu; archive=codeql-linux64.zip; \
	  tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	  curl -fsSL "https://github.com/github/codeql-cli-binaries/releases/download/v$(CODEQL_VERSION)/$$archive" -o "$$tmp/$$archive"; \
	  curl -fsSL "https://github.com/github/codeql-cli-binaries/releases/download/v$(CODEQL_VERSION)/$$archive.checksum.txt" -o "$$tmp/checksum"; \
	  (cd "$$tmp" && sha256sum -c checksum); \
	  unzip -q "$$tmp/$$archive" -d "$$tmp"; \
	  mv "$$tmp/codeql" "$(CODEQL_HOME)"

$(CODEQL_PACKS_STAMP): $(CODEQL)
	$(CODEQL) pack download $(CODEQL_CACHE_ARG) -- \
	  codeql/python-queries@$(CODEQL_PYTHON_QUERIES_VERSION) \
	  codeql/javascript-queries@$(CODEQL_JAVASCRIPT_QUERIES_VERSION)
	@touch $@

$(TRIVY):
	@mkdir -p $(@D)
	@set -eu; archive=trivy_$(TRIVY_VERSION)_Linux-64bit.tar.gz; \
	  tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	  curl -fsSL "https://github.com/aquasecurity/trivy/releases/download/v$(TRIVY_VERSION)/$$archive" -o "$$tmp/$$archive"; \
	  curl -fsSL "https://github.com/aquasecurity/trivy/releases/download/v$(TRIVY_VERSION)/trivy_$(TRIVY_VERSION)_checksums.txt" -o "$$tmp/checksums"; \
	  (cd "$$tmp" && grep -F "  $$archive" checksums > expected && test -s expected && sha256sum -c expected); \
	  tar -xzf "$$tmp/$$archive" -C "$$tmp" trivy; \
	  install -m 0755 "$$tmp/trivy" "$@"

tools: venv $(NODE_MODULES)/prettier $(GITLEAKS) $(CODEQL_PACKS_STAMP) $(TRIVY)
	@echo "All local quality and security tools are ready."

check-tools: $(GITLEAKS) $(CODEQL_PACKS_STAMP) $(TRIVY)
	@echo "gitleaks: $(GITLEAKS)"
	@echo "codeql:   $(CODEQL)"
	@echo "CodeQL packs: $(CODEQL_CACHE)"
	@echo "trivy:    $(TRIVY)"

$(NODE_MODULES)/prettier: package.json package-lock.json $(NODEENV_STAMP)
	$(NODE_PATH_PREFIX) NPM_CONFIG_CACHE="$(abspath $(TOOLS_DIR))/npm-cache" $(NODE_BIN)/npm ci --no-audit --fund=false

format-tools: venv $(NODE_MODULES)/prettier
	@echo "Python, Node.js, Ruff, shfmt, Prettier, and markdownlint are ready."

check-format-tools: venv $(NODE_MODULES)/prettier
	@missing=0; for t in ruff shfmt; do \
	  if [ -x "$(BIN)/$$t" ]; then echo "ok       $$t: $(BIN)/$$t"; else echo "MISSING  $$t"; missing=1; fi; done; \
	if [ -x "$(NODE_MODULES)/prettier" ]; then echo "ok       prettier: $(NODE_MODULES)/prettier"; else echo "MISSING  prettier"; missing=1; fi; \
	if [ -x "$(NODE_MODULES)/markdownlint-cli2" ]; then echo "ok       markdownlint-cli2: $(NODE_MODULES)/markdownlint-cli2"; else echo "MISSING  markdownlint-cli2"; missing=1; fi; \
	[ $$missing = 0 ]

format: format-tools
	$(BIN)/ruff format $(PY_FORMAT_SOURCES)
	@$(SHFMT) -w $(SH_SOURCES)
	$(NODE_PATH_PREFIX) $(NODE_MODULES)/prettier --write "web/**/*.{html,css,js}" $(MARKDOWN_SOURCES) $(JSON_SOURCES) $(YAML_SOURCES) $(XML_SOURCES) $(SVG_SOURCES)
	$(NODE_PATH_PREFIX) $(NODE_MODULES)/markdownlint-cli2 --fix $(MARKDOWN_SOURCES)

format-check: check-format-tools
	$(BIN)/ruff format --check $(PY_FORMAT_SOURCES)
	@$(SHFMT) -d $(SH_SOURCES)
	$(NODE_PATH_PREFIX) $(NODE_MODULES)/prettier --check "web/**/*.{html,css,js}" $(MARKDOWN_SOURCES) $(JSON_SOURCES) $(YAML_SOURCES) $(XML_SOURCES) $(SVG_SOURCES)
	$(NODE_PATH_PREFIX) $(NODE_MODULES)/markdownlint-cli2 $(MARKDOWN_SOURCES)

lint: venv $(NODE_MODULES)/prettier
	$(BIN)/ruff check $(PY_SOURCES)
	$(NODE_PATH_PREFIX) $(NODE_MODULES)/markdownlint-cli2 $(MARKDOWN_SOURCES)

fix-linter: venv
	$(BIN)/ruff check --fix $(PY_SOURCES)

$(REPORT_DIR):
	@mkdir -p $@

# ── SAST ──────────────────────────────────────────────────────────────────────
sast:
	@rc=0; for t in bandit shellcheck gitleaks codeql; do \
	  $(MAKE) --no-print-directory $$t || rc=1; done; \
	if [ $$rc = 0 ]; then echo "sast: all checks passed"; else echo "sast: FAILED (reports in $(REPORT_DIR))"; fi; \
	exit $$rc

bandit: venv | $(REPORT_DIR)
	@echo "== bandit ($(BANDIT_CONFIG)) =="
	$(BIN)/bandit -q -r $(PY_SOURCES) -c $(BANDIT_CONFIG) -f json -o $(REPORT_DIR)/bandit.json || true
	$(BIN)/bandit -r $(PY_SOURCES) -c $(BANDIT_CONFIG)

shellcheck: venv
	@echo "== shellcheck =="
	$(BIN)/shellcheck $(SHELLCHECK_FLAGS) $(SH_SOURCES)

gitleaks trivy: venv

gitleaks: $(GITLEAKS) | $(REPORT_DIR)
	@echo "== gitleaks (full git history) =="
	@rc=0; \
	  $(GITLEAKS) git --config config/gitleaks.toml --redact --no-banner --report-format sarif --report-path $(REPORT_DIR)/gitleaks.sarif . || rc=$$?; \
	  if [ -s "$(REPORT_DIR)/gitleaks.sarif" ]; then \
	    $(BIN)/sarif html --output $(REPORT_DIR)/gitleaks.html $(REPORT_DIR)/gitleaks.sarif || rc=$$?; \
	  fi; \
	  exit $$rc

codeql: venv $(CODEQL_PACKS_STAMP) | $(REPORT_DIR)
	@echo "== codeql ($(CODEQL_LANGS)) =="
	@mkdir -p build/codeql
	@rc=0; for lang in $(CODEQL_LANGS); do \
	  db=build/codeql/db-$$lang; sarif=$(REPORT_DIR)/codeql-$$lang.sarif; html_report=$(REPORT_DIR)/codeql-$$lang.html; \
	  $(CODEQL) database create $(CODEQL_CACHE_ARG) --verbosity=errors $$db --language=$$lang --source-root=. --overwrite \
	    --codescanning-config=codeql-config.yml >/dev/null || exit 1; \
	  $(CODEQL) database analyze $(CODEQL_CACHE_ARG) --verbosity=errors $$db --format=sarif-latest --output=$$sarif \
	    --sarif-category=$$lang codeql/$${lang%-typescript}-queries:codeql-suites/$${lang%-typescript}-security-and-quality.qls \
	    >/dev/null || exit 1; \
	  n=$$($(BIN)/python -c "import json,sys; print(sum(len(r['results']) for r in json.load(open(sys.argv[1]))['runs']))" $$sarif); \
	  $(BIN)/sarif html --output $$html_report $$sarif || rc=1; \
	  echo "codeql $$lang: $$n finding(s) -> $$sarif, $$html_report"; \
	  $(BIN)/sarif --check error summary $$sarif >/dev/null || rc=1; \
	done; exit $$rc

# ── SCA ───────────────────────────────────────────────────────────────────────
sca:
	@rc=0; for t in pip-audit trivy; do \
	  $(MAKE) --no-print-directory $$t || rc=1; done; exit $$rc

pip-audit: venv
	@echo "== pip-audit =="
	$(BIN)/pip-audit -r requirements.txt

trivy: $(TRIVY) | $(REPORT_DIR)
	@echo "== trivy fs =="
	@rc=0; \
	  $(TRIVY) fs --scanners vuln,secret,misconfig --skip-dirs .venv --skip-dirs $(VENV) --skip-dirs tests --skip-dirs .tools --skip-dirs node_modules --skip-dirs build \
	    --exit-code 1 --format sarif --output $(REPORT_DIR)/trivy.sarif . || rc=$$?; \
	  if [ -s "$(REPORT_DIR)/trivy.sarif" ]; then \
	    $(BIN)/sarif html --output $(REPORT_DIR)/trivy.html $(REPORT_DIR)/trivy.sarif || rc=$$?; \
	  fi; \
	  exit $$rc

sdl:
	@rc=0; $(MAKE) --no-print-directory sast || rc=1; $(MAKE) --no-print-directory sca || rc=1; exit $$rc

clean:
	rm -rf build/sast build/codeql
