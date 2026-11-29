# Makefile — wrapper cho make_knowledge.py

PYTHON ?= uv run python
NAME ?=
MAKE_KNOWLEDGE := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))tools/make_knowledge.py)

.PHONY: help knowledge-check knowledge-fix knowledge-index knowledge-all

help:
	@echo "Sử dụng:"
	@echo "  make knowledge-check NAME=dau-bung    — kiểm tra file knowledge"
	@echo "  make knowledge-fix NAME=dau-bung      — tự tách các dòng có '” + “'"
	@echo "  make knowledge-index NAME=dau-bung    — cập nhật INDEX.md"
	@echo "  make knowledge-all NAME=dau-bung      — check → fix → check → index"
	@echo ""
	@echo "Ví dụ cho lần đầu thêm đau bụng:"
	@echo "  make knowledge-all NAME=dau-bung"

knowledge-check:
	@if [ -z "$(NAME)" ]; then echo "✗ Thiếu NAME=...  (vd: make knowledge-check NAME=dau-bung)"; exit 1; fi
	@$(PYTHON) "$(MAKE_KNOWLEDGE)" check "$(NAME)"

knowledge-fix:
	@if [ -z "$(NAME)" ]; then echo "✗ Thiếu NAME=..."; exit 1; fi
	@$(PYTHON) "$(MAKE_KNOWLEDGE)" fix "$(NAME)"

knowledge-index:
	@if [ -z "$(NAME)" ]; then echo "✗ Thiếu NAME=..."; exit 1; fi
	@$(PYTHON) "$(MAKE_KNOWLEDGE)" index "$(NAME)"

knowledge-all:
	@if [ -z "$(NAME)" ]; then echo "✗ Thiếu NAME=..."; exit 1; fi
	@$(PYTHON) "$(MAKE_KNOWLEDGE)" all "$(NAME)"
