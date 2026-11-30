# Contributing to recipesage-mcp

Thanks for helping! This project is small and maintained in spare time, so please open an issue to discuss bigger changes before you start.

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) before changing anything structural. Recorded decisions are in [docs/decisions/](docs/decisions/).

## Branches and pull requests

- `main` is always releasable and is protected: every change goes through a pull request, with no direct pushes. CI (lint, type check, tests, secret scan) must pass, and a code owner must approve, before a change merges.
- Fork the repo if you aren't a collaborator. Name branches `fix/…`, `feat/…` or `docs/…`.
- Keep pull requests focused, and fill in the checklist in the PR template.
- Pull requests are squash-merged. Write the PR title as the commit message you'd want in history.

## Development setup

You need Docker. The test script runs everything in a container with Python 3.13 and uv:

```bash
./scripts_test.sh                         # ruff, format check, mypy and the full test suite
./scripts_test.sh tests/test_api.py -k login   # a subset of tests
./scripts_fmt.sh                          # auto-fix lint findings and format
./scripts_integration.sh                  # integration tests against a disposable RecipeSage stack
docker build -t recipesage-mcp:dev . && ./scripts_docker_smoke.sh recipesage-mcp:dev   # image smoke test
```

The integration script starts RecipeSage in Docker (compose project `recipesage-mcp-it`, port 7299 on localhost), registers throwaway accounts, runs `tests/integration/` and removes the stack. Set `KEEP_STACK=1` to keep it running between runs.

If you have uv installed locally, `uv sync` and `uv run pytest` work too.

To try the server, copy `.env.example` to `.env`, point it at a RecipeSage instance and account **you own and are happy to test against**, and run `uv run recipesage-mcp` (or add it to your MCP client). Don't commit `.env`, hostnames, account details or recipe content. The automated tests never contact a real instance.

## Rules for changes

- Use only RecipeSage's public API (`<api>/openapi.json` is authoritative).
- Writes must preserve everything they don't change. Recipe updates go through the merge helper.
- Never log or return passwords, tokens, OAuth codes or credential-bearing URLs. Add a test when you touch anything that handles them.
- Every new setting goes in `.env.example` and `docs/configuration.md`.

## Releases

A maintainer bumps `version` in `pyproject.toml` (and refreshes `uv.lock`) in a PR, then tags the merge commit `vX.Y.Z`. For a pre-release, `pyproject.toml` says e.g. `0.1.0b1` and the tag is `v0.1.0-beta.1`. The release workflow builds and pushes the image to GHCR and creates the GitHub release. See [decision 0004](docs/decisions/0004-packaging-and-releases.md).

## Labels

Label pull requests so the release notes sort themselves: `bug`, `enhancement`, `documentation` or `breaking change`. `skip-changelog` leaves a PR out of the notes.
