.PHONY: tests help install lint format tcheck commit-checks prepare gitleaks distcheck pypibuild pypipush container container-local container-web container-kosit
SHELL := /usr/bin/bash
# -e: with .ONESHELL only the last command's status would count otherwise
.SHELLFLAGS := -ec
.ONESHELL:

venv_activated=if [ -z $${VIRTUAL_ENV+x} ]; then printf "activating venv...\n" ; source .venv/bin/activate ; else printf "venv already activated\n"; fi

help:
	@printf "\ninstall\n\tinstall requirements\n"
	@printf "\nformat\n\tauto-format + fix imports with ruff\n"
	@printf "\nlint\n\tcheck formatting + lint with ruff (non-mutating)\n"
	@printf "\ntcheck\n\tstatic type checks with mypy\n"
	@printf "\ntests\n\tLaunch tests\n"
	@printf "\nprepare\n\tLaunch tests and commit-checks\n"
	@printf "\ncommit-checks\n\trun pre-commit checks on all files (needs a git repo)\n"
	@printf "\ngitleaks\n\tscan repo for leaked secrets (needs a git repo)\n"
	@printf "\npypibuild\n\tbuild package for pypi\n"
	@printf "\npypipush\n\tpush package to pypi\n"
	@printf "\ncontainer\n\tbuild + push both multi-arch images to ghcr.io (container-web / container-kosit for one)\n"
	@printf "\ncontainer-local\n\tbuild both images for the local arch only (no push)\n"

install: .venv

.venv: .venv/touchfile

# All deps (incl. dev) come from pyproject.toml —
# no separate requirements*.txt to keep in sync.
.venv/touchfile: pyproject.toml
	test -d .venv || python3.14 -m venv .venv
	source .venv/bin/activate
	pip install -e ".[dev]"
	touch .venv/touchfile

tests: .venv
	@$(venv_activated)
	pytest .

# ruff covers formatting + import sorting + linting (replaces black + isort).
format: .venv
	@$(venv_activated)
	ruff format .
	ruff check --fix .

lint: .venv
	@$(venv_activated)
	ruff format --check .
	ruff check .

tcheck: .venv
	@$(venv_activated)
	mypy .

gitleaks: .venv .git/hooks/pre-commit
	@$(venv_activated)
	pre-commit run gitleaks --all-files

.git/hooks/pre-commit: .venv
	@$(venv_activated)
	pre-commit install

commit-checks: .git/hooks/pre-commit
	@$(venv_activated)
	pre-commit run --all-files

prepare: tests commit-checks

# --- PyPI packaging -----------------------------------------------------
# Project name is `zugpferdchen` (pyproject.toml), so hatch emits
# dist/zugpferdchen-<version>.* (PEP 625 normalized, no separators to fold).
# Version is dynamic, read from zugpferdchen/__init__.py.
PKG_SOURCES := $(shell find zugpferdchen -type f -name '*.py')
VERSION := $(shell $(venv_activated) > /dev/null 2>&1 && hatch version 2>/dev/null || echo HATCH_NOT_FOUND)

dist/zugpferdchen-$(VERSION).tar.gz dist/zugpferdchen-$(VERSION)-py3-none-any.whl dist/.touchfile: $(PKG_SOURCES) pyproject.toml README_pypi.md
	@printf "VERSION: $(VERSION)\n"
	@$(venv_activated)
	hatch build --clean
	@touch dist/.touchfile

# Refuses to let a build artifact leave the machine if it carries any file outside
# the allowlist that pyproject.toml declares. Gates `pypibuild` and `pypipush`.
distcheck: dist/zugpferdchen-$(VERSION).tar.gz dist/zugpferdchen-$(VERSION)-py3-none-any.whl
	@$(venv_activated)
	python repo_scripts/check_dist_secrets.py

pypibuild: distcheck

dist/.touchfile_push: dist/zugpferdchen-$(VERSION).tar.gz dist/zugpferdchen-$(VERSION)-py3-none-any.whl
	@$(venv_activated)
	$(MAKE) distcheck
	hatch publish -r main
	@touch dist/.touchfile_push

pypipush: dist/.touchfile_push

# --- Container images (ghcr.io) -----------------------------------------
# Two images: zugpferdchen/web (Dockerfile, context = repo root) and zugpferdchen/kosit
# (kosit/Dockerfile). repo_scripts/build-*.sh carry the per-image settings and
# call the shared repo_scripts/build-container-multiarch.sh.
# The cluster follows :latest, so a push rolls out on its own.
container: container-web container-kosit

container-web:
	./repo_scripts/build-web.sh

container-kosit:
	./repo_scripts/build-kosit.sh

container-local:
	./repo_scripts/build-web.sh onlylocal
	./repo_scripts/build-kosit.sh onlylocal
