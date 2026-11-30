#!/usr/bin/env bash
# Integration tests against a disposable RecipeSage stack (tests/integration/compose.yaml).
#   ./scripts_integration.sh            # start the stack, run the tests, remove the stack
#   KEEP_STACK=1 ./scripts_integration.sh   # leave the stack running afterwards (faster reruns)
# The stack listens only on 127.0.0.1:${RS_IT_PORT:-7299} and uses its own compose project name.
set -euo pipefail
cd "$(dirname "$0")"
export RS_IT_PORT="${RS_IT_PORT:-7299}"
compose=(docker compose -p recipesage-mcp-it -f tests/integration/compose.yaml)

cleanup() { [[ "${KEEP_STACK:-}" == 1 ]] || "${compose[@]}" down --volumes --remove-orphans >/dev/null 2>&1; }
trap cleanup EXIT

"${compose[@]}" up -d --quiet-pull
echo "Waiting for RecipeSage on 127.0.0.1:${RS_IT_PORT}…"
for _ in $(seq 1 100); do
  if curl -fsS -o /dev/null "http://127.0.0.1:${RS_IT_PORT}/api/openapi.json"; then ready=1; break; fi
  sleep 3
done
if [[ -z "${ready:-}" ]]; then
  echo "RecipeSage did not come up; API logs:" >&2
  "${compose[@]}" logs --tail 50 api >&2
  exit 1
fi

if [[ -n "${CI:-}" ]]; then
  RS_IT_API_URL="http://127.0.0.1:${RS_IT_PORT}/api" uv run --no-sync pytest -q tests/integration "$@"
else
  docker run --rm --network host -v "$PWD:/src" -w /src \
    -e UV_PROJECT_ENVIRONMENT=/venv -e UV_LINK_MODE=copy -e RS_IT_API_URL="http://127.0.0.1:${RS_IT_PORT}/api" \
    -v recipesage-mcp-uv-cache:/root/.cache/uv \
    ghcr.io/astral-sh/uv:python3.13-bookworm-slim bash -c '
      set -e
      uv sync --locked --quiet
      uv run --no-sync pytest -q tests/integration "$@"' _ "$@"
fi
