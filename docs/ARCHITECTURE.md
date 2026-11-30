# Architecture

recipesage-mcp sits between MCP clients and a RecipeSage instance. It talks to RecipeSage only through the public REST API (`<api>/compat/v2/<router>/<procedure>`); it never touches RecipeSage's database. Design decisions are recorded in [decisions/](decisions/): [0001](decisions/0001-stack-and-auth-design.md) covers the stack and authentication, [0002](decisions/0002-http-oauth.md) the HTTP mode and its OAuth sign-in, [0003](decisions/0003-write-tools.md) the write tools, and [0004](decisions/0004-packaging-and-releases.md) the Docker image and releases.

```
MCP client ──stdio or Streamable HTTP──▶ recipesage-mcp ──HTTPS, Bearer <session>──▶ RecipeSage API
(Claude, …)                              (one RecipeSage session per signed-in user)
```

## Code layout (`src/recipesage_mcp/`)

| Module | Role |
|---|---|
| `__main__.py` | Entry point. Loads config, installs log redaction, picks the transport (stdio, or uvicorn for http). |
| `http_app.py` | Builds the http-mode ASGI app: MCP at `/mcp`, OAuth endpoints, sign-in page. |
| `config.py` | `Settings` (pydantic-settings). Validates per-transport requirements; errors name variables, never values. |
| `api.py` | `RecipeSageClient`: async httpx wrapper. Maps upstream failures to `RecipeSageError` / `RecipeSageAuthError` / `RecipeSageUnavailable`, and retries once after a 401 when its `TokenProvider` can refresh. |
| `stdio_auth.py` | Token providers for single-user mode: a fixed token, or email + password with lazy (re)login. |
| `redact.py` | Secret registry and pattern-based redaction, applied as a filter on every log handler. |
| `server.py` | Builds the `MCPServer`; a lifespan creates the client and exposes `AppContext` to tools. `AppContext.scope(ctx)` gives each tool call its user: the single configured user in stdio mode, or the signed-in user behind the request's token in http mode. |
| `oauth/provider.py` | http mode: the SDK's `OAuthAuthorizationServerProvider` (registration, codes, tokens, refresh, revocation), the `/login` page handlers, and per-call user resolution. |
| `oauth/store.py` | SQLite store for clients, pending sign-ins, codes, grants and tokens (hashes and ciphertext only). |
| `oauth/crypto.py`, `oauth/ratelimit.py`, `oauth/pages.py` | Token generation, hashing and encryption; sign-in failure limits; the server-rendered sign-in page. |
| `models.py` | Pydantic output models. Tools return structured content, and the SDK also sends it as JSON text. |
| `recipe_edit.py` | The update-merge helper: builds complete `updateRecipe`/`createRecipe` bodies (see "RecipeSage API notes"). |
| `tools/` | One module per area (`recipes`, `recipe_writes`, `labels`, `shopping`, `meal_plans`, `users`); write and delete tools are registered only when the feature flags allow. |

## Conventions

- **Queries are GET with query parameters; mutations are POST with a JSON body.** The OpenAPI spec at `<api>/openapi.json` is authoritative. Check it when adding an endpoint.
- **Errors reaching the model are `ToolError`s** with short, redacted messages (`tools/_common.upstream_errors`). Anything else becomes an opaque "Error executing tool", and the server logs the traceback (redacted).
- **Paging:** `searchRecipes` returns every match. Tools page the results themselves (`limit` up to 50, `offset`, `next_offset`) so a response never carries hundreds of recipes.
- **Links:** results include a web link built from `RECIPESAGE_WEB_URL` and `RECIPESAGE_RECIPE_URL_TEMPLATE`.
- **Annotations:** read tools carry `readOnlyHint`. Tools that only add data are non-destructive; `update_recipe` and `remove_labels_from_recipe` overwrite data and carry `destructiveHint`; delete tools carry `destructiveHint` and refuse to run without `confirm=true`.
- **Writes:** only a recipe's owner can change it, checked before any write. Write tools return the changed object as RecipeSage now has it, so the model can confirm what happened. See [0003](decisions/0003-write-tools.md).
- **Ids** are validated as UUIDs in the tool schema, so a malformed id never reaches RecipeSage.
- **Visibility is RecipeSage's.** The server adds no access of its own. Note that RecipeSage lets anyone who has a recipe's id open it (that's how recipe links work), so `get_recipe` returns any recipe by id. Search only returns the user's own recipes plus, with `include_friends`, recipes friends share with them.

## Tests

- `tests/` (unit): RecipeSage is mocked with `respx`, and tools are called through the SDK's in-process MCP client.
- `tests/test_http_oauth.py` drives the whole http-mode flow in-process (registration, sign-in page, tokens, tool calls, refresh, revocation, expiry), including the SDK's own OAuth client as an interop check. `tests/oauth_flow.py` is the shared flow driver.
- `tests/test_recipe_edit.py` round-trips a fully populated recipe through the merge helper and asserts nothing is lost; `tests/test_write_tools.py` checks every write tool's request body, the ownership and `confirm` checks, and which tools each flag combination registers.
- `tests/integration/` runs the real server against a disposable RecipeSage stack (`tests/integration/compose.yaml`, derived from the official self-host compose file) with freshly registered accounts. `./scripts_integration.sh` runs it locally and CI runs it on every PR. `test_write_live.py` updates recipes that have an image, labels, a linked recipe, nutrition and a last-made date, then compares every field. It never contacts a real instance.
- `scripts_docker_smoke.sh` checks a built image (hardened start, health, non-root, OAuth metadata, config errors); CI runs it on every PR.

## RecipeSage API notes

- `updateRecipe` replaces the whole recipe. Partial updates must re-send every unchanged field: text fields, `rating`, `folder`, `lastMadeAt`, `imageIds` (from `recipeImages[].imageId`, in order), `labelIds` (which replace the label set), `linkedRecipeIds` (from `recipeLinks[].linkedRecipe.id`) and all `nutrition*` fields. `recipe_edit.update_body` does this, and refuses when `getRecipe` returns a field it doesn't know.
- `createRecipe` requires `rating` to be present (`null` is fine).
- Ingredients and instructions are newline-separated text. A line like `[Heading]` is a section header.
- Times and yield are free text.
- Never exposed: `deleteAllRecipes`, `deleteRecipesByLabelIds`, `users/deleteUser`, `users/updateUser`, `labels/deleteLabels`, publishing under `discover/*`, `users/register`, and FCM and Stripe endpoints.

## Roadmap

1. ✅ **Scaffold:** repo, CI, config, stdio server with `whoami` and `search_recipes`, unit tests.
2. ✅ **Read tools** (`get_recipe`, labels, shopping lists, meal plans, ingredient search) and integration tests against a disposable RecipeSage stack in CI.
3. ✅ **HTTP transport + OAuth** (login page, encrypted token store, connector-compatible metadata).
4. ✅ **Write tools** with the update-merge helper and feature flags.
5. ✅ **Packaging:** Dockerfile, compose and reverse-proxy examples, GHCR release workflow, [deployment guide](deployment.md).
