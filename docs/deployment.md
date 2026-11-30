# Deployment

This guide runs the multi-user http server in Docker behind your own HTTPS reverse proxy, so that people can add it to claude.ai, the Claude apps or another MCP client and sign in with their own RecipeSage account. For a single user on one machine, stdio mode is simpler: see the [README](../README.md#quick-start-stdio-single-user).

```
Claude ──HTTPS──▶ reverse proxy ──http──▶ recipesage-mcp container ──▶ RecipeSage API
                  (TLS, your domain)       (port 8000, /data volume)
```

## What you need

- A RecipeSage instance (self-hosted or recipesage.com) and accounts on it. Accounts that sign in only with Google or Apple have no password and can't connect.
- A host with Docker and a reverse proxy that terminates HTTPS (Caddy, nginx, Traefik, …).
- A hostname for the server, e.g. `recipes-mcp.example.com`, pointing at your proxy. claude.ai has to reach it from the internet. If you use a CDN or tunnel in front of it, it must pass streamed responses through without buffering.

## The image

Releases are published to `ghcr.io/<owner>/recipesage-mcp` for `linux/amd64` and `linux/arm64`, tagged with the exact version (e.g. `0.1.0-beta.1`). Final releases are also tagged with the minor version (`0.1`) and `latest`; pre-releases (`-alpha`, `-beta`, `-rc`) only with their exact version. Pin an exact version and upgrade deliberately. The current releases are betas: expect rough edges, and read the release notes before upgrading.

The image:

- runs `recipesage-mcp` in http mode as an unprivileged user (uid 10001), listening on port 8000;
- keeps its token database in `/data` (declared as a volume);
- has a health check on `GET /healthz`;
- works with a read-only root filesystem and no Linux capabilities.

It sets `MCP_TRANSPORT=http`, `MCP_HOST=0.0.0.0`, `MCP_PORT=8000` and `DATA_DIR=/data`; you don't need to set them.

To build it yourself instead: `docker build -t recipesage-mcp .` from a checkout.

## 1. Configure

Make a directory for the deployment and copy in [`examples/compose.yaml`](../examples/compose.yaml) and [`examples/docker.env.example`](../examples/docker.env.example) (as `.env`):

```bash
mkdir recipesage-mcp-deploy && cd recipesage-mcp-deploy
cp /path/to/recipesage-mcp/examples/compose.yaml .
cp /path/to/recipesage-mcp/examples/docker.env.example .env
chmod 600 .env
```

In `compose.yaml`, replace `<owner>` in the image name and set the network to the one your reverse proxy uses. In `.env`, set at least:

| Variable | Value |
|---|---|
| `RECIPESAGE_API_URL` | Your RecipeSage API, e.g. `https://recipes.example.com/api`. If RecipeSage runs in Docker on the same host, you can use its internal address on a shared network instead (e.g. `http://recipesage-proxy/api`); attach the container to that network too. |
| `RECIPESAGE_WEB_URL` | The public RecipeSage address, for links in results. |
| `MCP_PUBLIC_URL` | `https://recipes-mcp.example.com`: the address clients use, with no path. |
| `TOKEN_ENCRYPTION_KEY` | A random secret: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `FORWARDED_ALLOW_IPS` | Your proxy's address or its Docker network range (`docker network inspect <network>` shows the subnet). Sign-in rate limits rely on it. |
| `ALLOWED_REDIRECT_HOSTS` | `claude.ai,claude.com,localhost` if only Claude clients and local tools (Claude Code, MCP Inspector) connect. |

Optional:

- `ALLOWED_EMAILS` or `ALLOWED_USER_IDS` restricts who may connect. Empty means any account on the RecipeSage instance.
- `ENABLE_DELETE_TOOLS=true` adds the delete tools (each call still needs `confirm=true`). `ENABLE_WRITE_TOOLS=false` makes the server read-only.

Every variable is described in [configuration.md](configuration.md).

## 2. Reverse proxy

The proxy must:

- terminate HTTPS for your hostname;
- forward everything to the container on port 8000, **keeping the original `Host` header** (the server rejects other hosts);
- not buffer responses, because MCP streams them;
- set `X-Forwarded-For`.

**Caddy** does all of that by default ([`examples/Caddyfile`](../examples/Caddyfile)):

```
recipes-mcp.example.com {
	reverse_proxy recipesage-mcp:8000
}
```

**nginx** needs a few settings ([`examples/nginx.conf`](../examples/nginx.conf)): `proxy_set_header Host $host`, `proxy_buffering off`, `proxy_http_version 1.1` and a long `proxy_read_timeout`.

If the proxy runs on the host rather than in Docker, publish the port on localhost only (`127.0.0.1:8000:8000`, commented out in the example) and set `FORWARDED_ALLOW_IPS=127.0.0.1`.

## 3. Start and check

```bash
docker compose up -d
docker compose ps                        # STATUS should become "healthy"
curl https://recipes-mcp.example.com/.well-known/oauth-protected-resource/mcp
```

The last command should return JSON whose `resource` is `https://recipes-mcp.example.com/mcp`. If it fails:

- **Wrong `resource`**: `MCP_PUBLIC_URL` doesn't match the hostname. Fix it and restart.
- **502**: the proxy can't reach the container. Check that both are on the same network and the proxy uses the service name and port 8000.
- **The container exits**: `docker compose logs` shows which setting is missing or invalid (never its value).

If signing in works but tool calls then fail with `421 Invalid Host header`, the proxy isn't passing the original `Host` header.

To try the whole flow before involving claude.ai, run [MCP Inspector](https://github.com/modelcontextprotocol/inspector) (`npx @modelcontextprotocol/inspector`), connect with transport "Streamable HTTP" to `https://recipes-mcp.example.com/mcp`, and sign in when asked.

## 4. Connect

Each person does this in their own Claude account:

1. In claude.ai, open **Settings → Connectors** and choose **Add custom connector**.
2. Enter a name and the URL `https://recipes-mcp.example.com/mcp`, then **Add**.
3. Select **Connect**. A sign-in page from this server opens: enter your RecipeSage email and password. The password goes to RecipeSage and is never stored.
4. Back in Claude, the RecipeSage tools are available in chats, and in the Claude mobile apps on the same account.

On a Team or Enterprise plan, an owner may have to add the connector for the organization first.

To disconnect, remove the connector in Claude. That signs the session out of RecipeSage. A RecipeSage session lasts about 60 days; after that, Claude asks you to sign in again.

## Upgrading

Read the release notes, change the image tag in `compose.yaml`, then:

```bash
docker compose pull && docker compose up -d
```

Signed-in users stay signed in across upgrades and restarts.

## Backups and keys

`/data` holds one SQLite database: registered clients, RecipeSage user ids, hashes of the tokens the server issued, and each user's RecipeSage session encrypted with `TOKEN_ENCRYPTION_KEY`. No passwords or recipe data are stored.

- Losing the volume, or changing the key, only signs everyone out; they reconnect and sign in again. Backing it up is optional.
- If you do back it up, keep the key out of the same backup: together they give access to every signed-in account until the sessions expire.
- If the key may have leaked, change it and restart. Everyone is signed out, and the old encrypted sessions become useless.

## Logs

Logs go to stderr (`docker compose logs`). At `INFO` they carry no passwords, tokens, codes or emails, and errors from RecipeSage are redacted. `LOG_LEVEL=DEBUG` adds request paths; use it only for troubleshooting.
