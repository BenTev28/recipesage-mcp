# Configuration

recipesage-mcp is configured only through environment variables. It also reads a `.env` file in the working directory if one exists; start from [`.env.example`](../.env.example). Variable names are case-insensitive.

The Docker image sets `MCP_TRANSPORT=http`, `MCP_HOST=0.0.0.0`, `MCP_PORT=8000` and `DATA_DIR=/data` for you; see [deployment](deployment.md).

The server checks its configuration at startup. When something is missing or invalid, it exits with a message that names the variable and never shows its value.

## RecipeSage instance

| Variable | Required | Default | Description |
|---|---|---|---|
| `RECIPESAGE_API_URL` | yes | | API base URL, e.g. `https://recipes.example.com/api`. Don't add `/compat`. For recipesage.com, use `https://api.recipesage.com`. In Docker, this can be an internal address (e.g. `http://recipesage-proxy/api`) while `RECIPESAGE_WEB_URL` stays public. |
| `RECIPESAGE_WEB_URL` | no | | Public web app URL, e.g. `https://recipes.example.com`. Used only to build recipe links; without it, results have no links. |
| `RECIPESAGE_RECIPE_URL_TEMPLATE` | no | `{web_url}/#/recipe/{id}` | How a recipe link is built. `{web_url}` is `RECIPESAGE_WEB_URL` without a trailing slash, and `{id}` is the recipe id. |

## Transport

| Variable | Default | Description |
|---|---|---|
| `MCP_TRANSPORT` | `stdio` | `stdio` runs a single-user server for a local MCP client. `http` runs the multi-user Streamable HTTP server, where each person signs in with their own RecipeSage account (see below). |
| `MCP_HOST` | `127.0.0.1` | Bind address in http mode. Use `0.0.0.0` inside a container. |
| `MCP_PORT` | `8000` | Port in http mode. |
| `MCP_PUBLIC_URL` | | Required in http mode. The URL clients use to reach the server through your reverse proxy, e.g. `https://recipes-mcp.example.com`. It must be HTTPS (plain http only for `localhost`) and a bare origin with no path. The MCP endpoint is `<MCP_PUBLIC_URL>/mcp`. |

## stdio mode credentials

Set **either** email + password **or** a session token.

| Variable | Description |
|---|---|
| `RECIPESAGE_EMAIL` | Your RecipeSage email. |
| `RECIPESAGE_PASSWORD` | Your RecipeSage password. The server logs in when first needed and logs in again if the session expires. |
| `RECIPESAGE_SESSION_TOKEN` | An existing RecipeSage session token, used instead of email + password. When it expires (after about 60 days), set a new one. |

Accounts that sign in only with Google or Apple have no password, so they can't use email + password.

## http mode

Each person connects with their own RecipeSage email and password on the server's sign-in page. The password is sent to RecipeSage and never stored. The server keeps each user's RecipeSage session encrypted, and issues its own short-lived tokens to the client. See [decision 0002](decisions/0002-http-oauth.md) for the details.

| Variable | Default | Description |
|---|---|---|
| `TOKEN_ENCRYPTION_KEY` | | Required in http mode; at least 32 characters. Encrypts the stored RecipeSage sessions. Generate one with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` and keep it secret. Changing it signs everyone out. |
| `DATA_DIR` | `./data` | Directory for the token database (`auth.sqlite3`). In Docker, mount a volume here. Deleting it signs everyone out. |
| `ALLOWED_EMAILS` | | Optional comma-separated list of RecipeSage emails allowed to connect (case-insensitive). |
| `ALLOWED_USER_IDS` | | Optional comma-separated list of RecipeSage user ids allowed to connect. |
| `ALLOWED_REDIRECT_HOSTS` | | Optional comma-separated list of hosts that clients may redirect to after sign-in, e.g. `claude.ai,claude.com,localhost`. Empty allows any https redirect (and http only to localhost). Setting it stops someone registering a client that sends sign-ins to their own site. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Addresses of your reverse proxy, comma-separated (CIDR ranges allowed, `*` trusts everyone). The server takes the client IP from `X-Forwarded-For` only from these, which matters for sign-in rate limits. In Docker, set it to the proxy's address or network range. |

When both account allow-lists are empty, any account on the configured RecipeSage instance can connect.

Your reverse proxy must pass the original `Host` header through. The server only accepts requests for the host in `MCP_PUBLIC_URL` (and localhost).

### Connecting a client

Add `<MCP_PUBLIC_URL>/mcp` as a remote MCP server or custom connector. The client discovers the sign-in from the server and registers itself automatically, using Dynamic Client Registration. For claude.ai, the redirect hosts are `claude.ai` and `claude.com`. Claude Code and MCP Inspector redirect to `localhost`.

Removing the connector in the client revokes its tokens, if the client supports revocation, and signs that session out of RecipeSage. Sessions that RecipeSage expires (after about 60 days) make the client ask the user to sign in again.

## Feature flags

| Variable | Default | Description |
|---|---|---|
| `ENABLE_WRITE_TOOLS` | `true` | Register tools that create or change recipes, labels on recipes, shopping list items and meal plan items. |
| `ENABLE_DELETE_TOOLS` | `false` | Also register tools that delete a recipe, shopping list items or meal plan items. Needs `ENABLE_WRITE_TOOLS` too. Each call requires an explicit `confirm=true`. |

Disabled tools aren't registered at all, so clients don't see them.

## Operational

| Variable | Default | Description |
|---|---|---|
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. Logs go to stderr. Secrets are redacted at every level, but `DEBUG` also logs request paths. |
| `HTTP_TIMEOUT_SECONDS` | `30` | Timeout for each request to RecipeSage. |
