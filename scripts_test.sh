#!/usr/bin/env bash
# Lint, type check and unit tests in a throwaway container (the host needs only Docker).
#   ./scripts_test.sh                 # everything
#   ./scripts_test.sh tests/test_api.py -k login   # a subset of tests (lint/type check still run)
set -euo pipefail
cd "$(dirname "$0")"
docker run --rm -v "$PWD:/src" -w /src \
  -e UV_PROJECT_ENVIRONMENT=/venv -e UV_LINK_MODE=copy \
  -v recipesage-mcp-uv-cache:/root/.cache/uv \
  ghcr.io/astral-sh/uv:python3.13-bookworm-slim bash -c '
    set -e
    uv sync --locked --quiet
    uv run --no-sync ruff check .
    uv run --no-sync ruff format --check .
    uv run --no-sync mypy
    uv run --no-sync pytest -q "$@"' _ "$@"
