# Project Makefile.
#
#   make check          all checks, inside the check image (ci/Dockerfile), same as CI
#   make check-native   all checks, with the tools of the current machine

.PHONY: check check-native lint typecheck test

check:
	@ci/in-container $(MAKE) --no-print-directory check-native

check-native: lint typecheck test

lint:
	yamllint --strict .
	pymarkdown --config .pymarkdown.json scan -r --exclude .git .
	ruff check src tests ci
	ruff format --check src tests ci

typecheck:
	mypy --strict

test:
	pytest -q tests
