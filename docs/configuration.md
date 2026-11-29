# Configuration

recipesage-mcp is configured only through environment variables. It also reads a `.env` file in the working directory if one exists; start from [`.env.example`](../.env.example). Variable names are case-insensitive.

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
| `MCP_TRANSPORT` | `stdio` | `stdio` runs a single-user server for a local MCP client. `http` is the multi-user Streamable HTTP server with OAuth sign-in (planned; it currently exits with a message). |
| `MCP_HOST` | `127.0.0.1` | Bind address in http mode. Use `0.0.0.0` inside a container. |
| `MCP_PORT` | `8000` | Port in http mode. |
| `MCP_PUBLIC_URL` | | Required in http mode. The HTTPS URL clients use to reach the server, used in OAuth metadata and redirects. |

## stdio mode credentials

Set **either** email + password **or** a session token.

| Variable | Description |
|---|---|
| `RECIPESAGE_EMAIL` | Your RecipeSage email. |
| `RECIPESAGE_PASSWORD` | Your RecipeSage password. The server logs in when first needed and logs in again if the session expires. |
| `RECIPESAGE_SESSION_TOKEN` | An existing RecipeSage session token, used instead of email + password. When it expires (after about 60 days), set a new one. |

Accounts that sign in only with Google or Apple have no password, so they can't use email + password.

## http mode (planned)

| Variable | Description |
|---|---|
| `TOKEN_ENCRYPTION_KEY` | Required in http mode. Encrypts the RecipeSage session tokens stored for signed-in users. Generate one with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` and keep it secret. If you change it, everyone has to sign in again. |
| `DATA_DIR` | Directory for the token database (default `./data`). In Docker, mount a volume here. |
| `ALLOWED_EMAILS` | Optional comma-separated list of RecipeSage emails allowed to connect (case-insensitive). |
| `ALLOWED_USER_IDS` | Optional comma-separated list of RecipeSage user ids allowed to connect. |

When both allow-lists are empty, any account on the configured instance can connect.

## Feature flags

| Variable | Default | Description |
|---|---|---|
| `ENABLE_WRITE_TOOLS` | `true` | Register tools that create or change data (planned for a later release). |
| `ENABLE_DELETE_TOOLS` | `false` | Register tools that delete data (planned). Each one also requires an explicit `confirm` argument. |

Disabled tools aren't registered at all, so clients don't see them.

## Operational

| Variable | Default | Description |
|---|---|---|
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. Logs go to stderr. Secrets are redacted at every level, but `DEBUG` also logs request paths. |
| `HTTP_TIMEOUT_SECONDS` | `30` | Timeout for each request to RecipeSage. |
