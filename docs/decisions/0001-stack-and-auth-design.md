# 0001: Stack, transports and authentication design

- Status: accepted
- Date: 2026-11-29

## Context

RecipeSage has a public REST API (generated from its tRPC router, with an OpenAPI spec at `<api>/openapi.json`) but no MCP endpoint, and no community MCP server existed. We want a server that:

- serves several people, each acting only as their own RecipeSage account;
- works with claude.ai custom connectors and the Claude mobile apps, which need a remote server with OAuth;
- also runs locally for one person (Claude Code/Desktop) without OAuth;
- works against any RecipeSage instance, configured only through environment variables.

RecipeSage itself is not an OAuth provider. Its accounts sign in with email and password (`POST users/login` returns a session token valid for about 60 days), or with Google or Apple.

## Decision

**Stack.** Python 3.13+, the official MCP Python SDK 2.x (`MCPServer`, formerly FastMCP), `httpx` for upstream calls, and `pydantic` / `pydantic-settings` for models and configuration. This matches the maintainer's other projects. Tooling runs through `uv`, in a container on hosts without Python tooling.

**Transports.**

1. *Streamable HTTP, multi-user*: the main mode, run in Docker behind the operator's HTTPS reverse proxy.
2. *stdio, single-user*: credentials (email + password, or a session token) come from the environment, and there's no OAuth.

**Authentication in HTTP mode.** The server is an OAuth 2.1 authorization server in front of RecipeSage's password login:

- It implements the MCP authorization spec: protected-resource metadata, authorization-server metadata, PKCE (S256 only) and Dynamic Client Registration. It will also support Client ID Metadata Documents if the SDK does.
- `/authorize` renders a small login page with CSRF protection. The server exchanges the submitted email and password for a RecipeSage session and never stores the password.
- The RecipeSage session token is stored encrypted at rest (key from `TOKEN_ENCRYPTION_KEY`) in SQLite, linked to the opaque access and refresh tokens the server issues. Issued tokens are stored only as hashes.
- When the upstream session is no longer valid, the MCP token fails and the client signs in again. There are no stored credentials to retry with.
- Optional allow-lists (`ALLOWED_EMAILS`, `ALLOWED_USER_IDS`). Login attempts are rate-limited per IP and per email, and failures show a generic message.
- Revoking a connection logs out upstream and deletes the stored token.
- Google- and Apple-only accounts are out of scope for v1.

**Tool scope for v1.** Read tools plus write tools, with writes enabled by default (`ENABLE_WRITE_TOOLS`). Delete tools exist only behind `ENABLE_DELETE_TOOLS` (off by default), and each requires a `confirm` argument and carries the MCP destructive hint. Bulk-destructive and account-level endpoints are never exposed. Disabled tools aren't registered at all.

**Data integrity.** RecipeSage's `updateRecipe` replaces the whole recipe, so every partial update goes through a single tested helper. It reads the recipe and sends back every field it doesn't change, including images, labels, linked recipes and nutrition.

## Consequences

- Operators must run the server behind HTTPS with a public hostname for the multi-user mode.
- Users type their RecipeSage password into our login page rather than RecipeSage's. That's acceptable because the server is self-hosted by the same people who host RecipeSage, but the login page must make clear which instance it signs in to.
- Losing the token database only forces users to sign in again.
- SDK 2.x is new: its OAuth server support is checked against current claude.ai connector requirements when milestone 3 starts. If the TypeScript SDK turns out to be materially better there, that is raised as a new decision rather than switched silently.
