# recipesage-mcp: working rules

An unofficial MCP server for [RecipeSage](https://github.com/julianpoy/RecipeSage). Read `docs/ARCHITECTURE.md` and `docs/decisions/` before changing anything structural.

## Standing requirements

1. **Use only RecipeSage's public HTTP API** (`<base>/api`, OpenAPI at `<base>/api/openapi.json`). Never touch its database.
2. **Data integrity:** a write changes only what the user asked to change and preserves everything else. `updateRecipe` replaces the whole recipe, so every recipe update goes through the tested merge helper (see ARCHITECTURE "RecipeSage API notes"). No bulk-destructive tools.
3. **Security:** never log, return or echo passwords, session tokens, OAuth codes or credential-bearing URLs. Logs at INFO and above must carry no secrets, and upstream error text is redacted. Never ask a user to paste secrets into chat.
4. **Generic by default:** no personal hostnames, emails, account names, recipe or list names in code, defaults, tests, docs or examples. Use `example.com`-style placeholders. All endpoints and account details come from the environment (`.env`, git-ignored). Every setting is in `.env.example` and `docs/configuration.md`.
5. **Not affiliated with RecipeSage.** Don't use its logo or branding. The name may only be used to say what this connects to.
6. **Tests never touch a real RecipeSage instance or real user data.** Unit tests mock HTTP with `respx`. Integration tests use a disposable stack.

## Workflow

- Every change reaches `main` through a pull request. `main` is protected: the required CI checks (`lint`, `typecheck`, `tests`, `secret-scan`) must pass and a code owner must approve. Work on a branch (`feat/…`, `fix/…`, `docs/…`), commit as you go and open a PR. Don't merge with `--admin` (bypassing review) unless the user says so for that PR.
- Record design decisions in `docs/decisions/NNNN-title.md`.
- Contributor-facing rules are in `CONTRIBUTING.md`; keep them consistent with this file.
- The GitHub account name is going to change: don't hard-code it anywhere new. Derive it with `gh api user -q .login`.
- Git identity is already configured globally; don't set a repo-local one.

## Commands

- `./scripts_test.sh [pytest args]`: ruff, ruff format check, mypy (strict) and pytest in a uv container. The host needs only Docker.
- `./scripts_fmt.sh`: ruff --fix and ruff format.
- `./scripts_integration.sh`: integration tests against a disposable RecipeSage stack (`KEEP_STACK=1` keeps it up). Never point integration tests at a real instance.
- `docker build -t recipesage-mcp:dev . && ./scripts_docker_smoke.sh recipesage-mcp:dev`: build the image and smoke-test it.
- After changing dependencies in `pyproject.toml`, refresh the lock file: `docker run --rm -v "$PWD:/src" -w /src ghcr.io/astral-sh/uv:python3.13-bookworm-slim uv lock`.

## SDK notes (mcp 2.x)

- `FastMCP` is now `mcp.server.mcpserver.MCPServer`. `ToolError` (from `mcp.server.mcpserver.exceptions`) is the deliberate, model-visible failure.
- `mcp_types` models use snake_case fields (`read_only_hint`, `is_error`, `structured_content`).
- Tool signatures are evaluated at runtime, so their annotations must be importable names (not `TYPE_CHECKING`-only ones). Tools take `ctx: Context[Any, Any]` and get state through `tools._common.app(ctx)`, which returns the current user's scope in both transports. Never cache per-user data on `AppContext` itself.
- In Streamable HTTP the server lifespan is entered once (by the session manager), not per session. The bearer token of a tool call is on `ctx.request_context.request.scope["user"]` (`oauth.provider.access_token_from`).
- Build `AuthSettings` from strings (`model_validate`): passing `AnyHttpUrl` objects adds a trailing slash to a bare-origin issuer, which breaks exact issuer matching.
- The SDK's HTTP client uses `httpx2`, not `httpx`: respx mocks only RecipeSage calls, and tests reach the ASGI app through `httpx2.ASGITransport` (see `tests/oauth_flow.py`). Run the app's lifespan inside the test (`app.router.lifespan_context`), not in a fixture, since anyio task groups must exit in the task that entered them.

## RecipeSage behaviour learned from the integration stack

- Friends' recipes show up in search (`includeAllFriends`) only if the friend shares them through their profile (`users/updateMyProfile` with an `all-recipes` item), not from the friendship alone.
- `getRecipe` returns any recipe by id, even to non-friends (recipe links are public by design).
- Error bodies include server stack traces. Only the `message` field is ever surfaced.
- Shopping list items without a category have `categoryTitle: "::uncategorized"`. Meal plan items need a non-empty title.
- The self-host API won't start without `AI_PROVIDER` set.
- `getRecipe` returns exactly the fields in `recipe_edit.KNOWN_RECIPE_KEYS` (v4.1.0); `lastMadeAt` comes back as `YYYY-MM-DD`, which is also what updates must send.
- On the integration stack, a new recipe kept only the first of two `imageIds` (presumably the per-account image limit). Unit tests cover image order instead.
- `images/createRecipeImageFromUrl` won't fetch from private addresses. Tests upload images with multipart `POST <api>/images/createRecipeImage` (field `file`).
- `clip` lives at `<api>/clip`, outside `/compat/v2`.
