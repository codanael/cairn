# Project Makefile. The factory contract (check, check-native, hooks, gate)
# comes from the kit; this file only says how to lint and test this project.
FACTORY_DIR := .factory
include $(FACTORY_DIR)/factory.mk

# Add more gates here as code lands, e.g. FACTORY_CHECK_TARGETS := lint typecheck test
FACTORY_CHECK_TARGETS := lint typecheck test

# When the backend lands, point the kit at the project toolchain image:
export FACTORY_DOCKERFILE := ci/Dockerfile

.PHONY: lint typecheck test

lint:
	yamllint --strict .
	pymarkdown --config .pymarkdown.json scan -r --exclude .git --exclude .factory .
	ruff check src tests ci
	ruff format --check src tests ci

typecheck:
	mypy --strict

test:
	pytest -q tests
