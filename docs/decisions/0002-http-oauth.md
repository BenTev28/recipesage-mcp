# 0002: HTTP mode and the OAuth sign-in

- Status: accepted
- Date: 2026-11-29
- Builds on: [0001](0001-stack-and-auth-design.md)

## Context

Decision 0001 settled the shape: an OAuth 2.1 authorization server in front of RecipeSage's password login. When building it we checked two open points.

- **SDK support.** MCP Python SDK 2.3 ships a complete authorization-server framework. It covers the metadata endpoints (RFC 8414, RFC 9728), `/authorize` with PKCE (S256 only), `/token`, Dynamic Client Registration (RFC 7591), revocation (RFC 7009) and bearer-token middleware. The application supplies an `OAuthAuthorizationServerProvider`: storage, the login step and token issuing. Server-side Client ID Metadata Documents aren't supported, only the metadata field. The TypeScript SDK offered nothing that would justify switching.
- **claude.ai.** Custom connectors register through DCR and use the callback `https://claude.ai/api/mcp/auth_callback`. Anthropic says it may move to `https://claude.com/api/mcp/auth_callback`. Clients that can't use DCR can be given a client id and secret by hand.

## Decision

**Endpoints.** These are served at the root of `MCP_PUBLIC_URL`, which must be a bare origin:

| Path | Served by |
|---|---|
| `/mcp` | Streamable HTTP MCP endpoint (bearer token required) |
| `/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-authorization-server` | SDK (metadata) |
| `/authorize`, `/token`, `/register`, `/revoke` | SDK, calling our provider |
| `/login` | Ours: the sign-in page |
| `/healthz` | Ours: liveness |

**Sign-in.**

- `/authorize` records the request as a *pending sign-in* that expires after 10 minutes, and redirects the browser to `/login?txn=…`.
- The page names the RecipeSage instance, the client's name and the host it will redirect back to. Users can then spot a link that would send their access to someone else, which is the usual phishing risk of open DCR. Operators can also restrict redirect hosts with `ALLOWED_REDIRECT_HOSTS`.
- CSRF and browser binding: the first browser to open the page gets an HttpOnly, SameSite=Lax cookie tied to that sign-in. A POST without it is refused, so a cross-site form can't submit, and a second browser can't use the link.
- On submit, the server calls `users/login`. A failure always shows "Invalid email or password." Failures are rate-limited in memory: 5 per email and 20 per IP in 15 minutes. With a reverse proxy, uvicorn trusts `X-Forwarded-For` only from `FORWARDED_ALLOW_IPS`. Logs carry no submitted email at any level.
- The password is never stored. In this mode it isn't even added to the process-wide redaction list, because that list would grow with every user's credentials.
- Allow-lists (`ALLOWED_EMAILS`, `ALLOWED_USER_IDS`) are checked after a successful login. A refused account is logged out of RecipeSage straight away.
- The pending sign-in is single-use. Success redirects with a one-time code (5 minutes), `state` and the RFC 9207 `iss`.

**Tokens and storage.** SQLite at `DATA_DIR/auth.sqlite3`, with the directory mode 0700 and the file mode 0600.

- Codes, access tokens (1 hour) and refresh tokens (30 days) are 256-bit random values. They carry prefixes (`rsm_ac_`, `rsm_at_`, `rsm_rt_`) that log redaction recognises, and are stored only as SHA-256 hashes.
- A *grant* is one completed sign-in: one user and one client. It holds the RecipeSage session token, encrypted with Fernet under a key derived (HKDF-SHA256) from `TOKEN_ENCRYPTION_KEY`, which must be at least 32 characters.
- Redeeming a code and rotating a refresh token are atomic and single-use. Every refresh rotates both tokens.
- Tokens are bound to this server at issue time: an `/authorize` request whose RFC 8707 `resource` names another server is refused.

**Upstream session lifetime.**

- Each refresh calls `users/validateSession`. If RecipeSage says the session is gone, the grant is deleted and the client gets `invalid_grant`, so it signs the user in again. If RecipeSage is unreachable, the refresh goes ahead and the next refresh checks again.
- If RecipeSage rejects the session during a tool call, the grant is deleted and the tool returns an error saying to sign in again.
- Revoking a token logs out of RecipeSage and deletes the grant.
- A maintenance task runs every 10 minutes. It deletes expired sign-ins, codes and tokens, and logs out the RecipeSage sessions of abandoned codes and dead grants.

**Per-user calls.** One `httpx` connection pool serves everyone. For each tool call, the access token on the HTTP request is resolved to its grant. The call then gets a client that uses that grant's RecipeSage session, plus the user's id from the token. The tool code is the same in both modes.

**Host and origin checks.** The MCP endpoint accepts the public host and loopback in the `Host` header. It accepts Origins of the public origin, claude.ai, claude.com and loopback (browser-based tools such as MCP Inspector).

**Scope.** There's a single scope, `recipes`, granted by default. Access is otherwise whatever the RecipeSage account can do.

**Not done.**

- **Client ID Metadata Documents:** not supported by the SDK yet. DCR covers claude.ai and the MCP clients we know of.
- **Enterprise ID-JAG grants (SEP-990):** RecipeSage has no identity provider to trust.
- **Google- or Apple-only RecipeSage accounts:** these have no password to sign in with.

## Consequences

- Users must reach the server over HTTPS at a stable public hostname, and the reverse proxy must pass the original `Host`.
- Losing `auth.sqlite3` or changing `TOKEN_ENCRYPTION_KEY` signs everyone out. Nothing else is lost.
- Rate-limit state is per process and resets on restart. That's fine for a small self-hosted server; a multi-replica deployment would need shared state, which isn't planned.
- Each sign-in creates its own RecipeSage session, visible as a separate login in RecipeSage.
