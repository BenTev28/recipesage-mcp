#!/usr/bin/env bash
# Auto-fix lint findings and format the code, in the same container as scripts_test.sh.
set -euo pipefail
cd "$(dirname "$0")"
docker run --rm -v "$PWD:/src" -w /src \
  -e UV_PROJECT_ENVIRONMENT=/venv -e UV_LINK_MODE=copy \
  -v recipesage-mcp-uv-cache:/root/.cache/uv \
  ghcr.io/astral-sh/uv:python3.13-bookworm-slim bash -c '
    set -e
    uv sync --locked --quiet
    uv run --no-sync ruff check --fix --quiet . || true
    uv run --no-sync ruff format --quiet .'
