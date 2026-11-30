# Factory make contract. Include it from the project Makefile:
#
#   FACTORY_DIR := .factory
#   include $(FACTORY_DIR)/factory.mk
#   lint: ; ...
#   test: ; ...
#
# Then every harness, git hook and CI system runs the same thing:
#
#   make check          all checks, inside the pinned container
#   make check-native   all checks, with the tools of the current machine
#   make hooks          install the git hooks for this clone
#
# FACTORY_CHECK_TARGETS lists what `check` runs. Add e2e, typecheck, ... there.

FACTORY_DIR ?= .factory
FACTORY_CHECK_TARGETS ?= lint test

.PHONY: check check-native factory-verify hooks gate

check:
	@$(FACTORY_DIR)/bin/in-container $(MAKE) --no-print-directory check-native

check-native: $(FACTORY_CHECK_TARGETS) factory-verify

factory-verify:
	@$(FACTORY_DIR)/bin/verify

hooks:
	git config core.hooksPath $(FACTORY_DIR)/git-hooks
	@echo "factory: git hooks enabled (pre-commit guards protected paths, commit-msg checks Conventional Commits, pre-push runs make check)"

gate:
	@$(FACTORY_DIR)/bin/check-gate
