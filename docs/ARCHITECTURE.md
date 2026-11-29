# Architecture

recipesage-mcp sits between MCP clients and a RecipeSage instance. It talks to RecipeSage only through the public REST API (`<api>/compat/v2/<router>/<procedure>`); it never touches RecipeSage's database. Design decisions are recorded in [decisions/](decisions/); [0001](decisions/0001-stack-and-auth-design.md) covers the stack and authentication.

```
MCP client ──stdio or Streamable HTTP──▶ recipesage-mcp ──HTTPS, Bearer <session>──▶ RecipeSage API
(Claude, …)                              (one RecipeSage session per signed-in user)
```

## Code layout (`src/recipesage_mcp/`)

| Module | Role |
|---|---|
| `__main__.py` | Entry point. Loads config, installs log redaction, picks the transport. |
| `config.py` | `Settings` (pydantic-settings). Validates per-transport requirements; errors name variables, never values. |
| `api.py` | `RecipeSageClient`: async httpx wrapper. Maps upstream failures to `RecipeSageError` / `RecipeSageAuthError` / `RecipeSageUnavailable`, and retries once after a 401 when its `TokenProvider` can refresh. |
| `stdio_auth.py` | Token providers for single-user mode: a fixed token, or email + password with lazy (re)login. |
| `redact.py` | Secret registry and pattern-based redaction, applied as a filter on every log handler. |
| `server.py` | Builds the `MCPServer`; a lifespan creates the client and exposes `AppContext` to tools. |
| `models.py` | Pydantic output models. Tools return structured content, and the SDK also sends it as JSON text. |
| `tools/` | One module per area; `register_tools()` registers only the groups the feature flags allow. |

## Conventions

- **Queries are GET with query parameters; mutations are POST with a JSON body.** The OpenAPI spec at `<api>/openapi.json` is authoritative. Check it when adding an endpoint.
- **Errors reaching the model are `ToolError`s** with short, redacted messages (`tools/_common.upstream_errors`). Anything else becomes an opaque "Error executing tool", and the server logs the traceback (redacted).
- **Paging:** `searchRecipes` returns every match. Tools page the results themselves (`limit` up to 50, `offset`, `next_offset`) so a response never carries hundreds of recipes.
- **Links:** results include a web link built from `RECIPESAGE_WEB_URL` and `RECIPESAGE_RECIPE_URL_TEMPLATE`.
- **Annotations:** read tools carry `readOnlyHint`. Delete tools will carry `destructiveHint` and need a `confirm` argument.

## RecipeSage API notes

- `updateRecipe` replaces the whole recipe. Partial updates must re-send every unchanged field: text fields, `rating`, `folder`, `lastMadeAt`, `imageIds` (from `recipeImages[].imageId`, in order), `labelIds` (which replace the label set), `linkedRecipeIds` (from `recipeLinks[].linkedRecipe.id`) and all `nutrition*` fields. A single tested merge helper will do this.
- `createRecipe` requires `rating` to be present (`null` is fine).
- Ingredients and instructions are newline-separated text. A line like `[Heading]` is a section header.
- Times and yield are free text.
- Never exposed: `deleteAllRecipes`, `deleteRecipesByLabelIds`, `users/deleteUser`, `users/updateUser`, `labels/deleteLabels`, publishing under `discover/*`, `users/register`, and FCM and Stripe endpoints.

## Roadmap

1. **Scaffold** (this release): repo, CI, config, stdio server with `whoami` and `search_recipes`, unit tests.
2. **Read tools** (`get_recipe`, labels, shopping lists, meal plans, ingredient search) and integration tests against a disposable RecipeSage stack in CI.
3. **HTTP transport + OAuth** (login page, encrypted token store, connector-compatible metadata).
4. **Write tools** with the update-merge helper and feature flags.
5. **Packaging:** Dockerfile, compose example, GHCR release, deployment guide.
