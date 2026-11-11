.PHONY: help setup test build install-global

help:
	@echo "llm-wiki-toolbox"
	@echo "  make setup           uv sync"
	@echo "  make test            uv run pytest"
	@echo "  make build           uv build --wheel"
	@echo "  make install-global  uv tool install --editable '.[all]' (puts llm-wiki on PATH)"

setup:
	uv sync

test:
	uv run pytest

build:
	uv build --wheel

install-global:
	uv tool install --editable '.[all]'
