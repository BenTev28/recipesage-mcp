# 0004: Packaging and releases

- Status: accepted
- Date: 2026-11-30
- Builds on: [0001](0001-stack-and-auth-design.md), [0002](0002-http-oauth.md)

## Context

Decision 0001 put the multi-user server in Docker behind the operator's own HTTPS reverse proxy. The image needs to be small, safe to run with default settings, and easy to pin and upgrade. Nothing in it may be specific to one deployment.

## Decision

**Image** (`Dockerfile`):

- Two stages. A uv stage installs the locked dependencies (`uv sync --locked --no-dev`) and the project into a virtualenv. The runtime stage is `python:3.13-slim-bookworm` with only that virtualenv copied in: no uv, compilers or build files.
- It defaults to http mode (`MCP_TRANSPORT=http`, `MCP_HOST=0.0.0.0`, `MCP_PORT=8000`, `DATA_DIR=/data`). stdio mode still works by overriding `MCP_TRANSPORT`, but isn't the image's purpose.
- It runs as a fixed unprivileged user (uid/gid 10001), so volume permissions are predictable. `/data` is created owned by that user, mode 700.
- The health check calls `GET /healthz` with Python's standard library, so no curl is needed in the image.
- It needs no writable root filesystem and no capabilities. The example compose file runs it `read_only`, with `cap_drop: ALL` and `no-new-privileges`.
- `.dockerignore` is an allow-list (`pyproject.toml`, `uv.lock`, `README.md`, `LICENSE`, `src/`), so a local `.env` or `data/` can never end up in an image.

**Examples, not a deployment.** `examples/` has a compose file, an env file template and Caddy and nginx site blocks, all with `example.com` names and a `<owner>` placeholder. `deploy/` stays git-ignored for an operator's real files.

**Releases** (`.github/workflows/release.yml`). Pushing a tag `vX.Y.Z` (or `vX.Y.Z-alpha.N`, `-beta.N`, `-rc.N` for a pre-release):

1. checks that the tag matches the version in `pyproject.toml`, which uses the PEP 440 spelling (`v0.1.0-beta.1` ↔ `0.1.0b1`);
2. runs the unit tests;
3. builds `linux/amd64` and `linux/arm64` and pushes `ghcr.io/<owner>/<repo>` tagged with the exact version and, for final releases only, `X.Y` and `latest`, with provenance and an SBOM;
4. creates a GitHub release with generated notes, marked as a pre-release for pre-release tags (`.github/release.yml` sorts them by PR label).

The owner comes from `github.repository` at run time, so renaming the account needs no change. Tags are created by a maintainer from `main` after a release PR bumps the version.

**CI** builds the image on every pull request and runs `scripts_docker_smoke.sh`. It checks that the image starts read-only with no capabilities, becomes healthy, runs as non-root, serves OAuth metadata for `MCP_PUBLIC_URL`, and exits with status 2 on bad configuration. It is not a required check yet. Dependabot also updates the base images.

**Versioning.** Semantic versioning. The first public image is a beta, `0.1.0-beta.1`, until the server has run in a real deployment. While it's `0.x`, a minor release may change settings or tool behaviour, which the release notes will call out.

## Consequences

- Operators pin an exact tag and upgrade by changing it. `latest` exists for convenience but isn't recommended.
- Base images are pinned by tag, not digest. Dependabot proposes updates; rebuilding picks up Debian security fixes only on the next release.
- The GHCR package's visibility is set once in GitHub after the first release (packages created from Actions may start private).
