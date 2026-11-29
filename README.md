# recipesage-mcp

An **unofficial** [Model Context Protocol](https://modelcontextprotocol.io) server for [RecipeSage](https://github.com/julianpoy/RecipeSage), the self-hostable recipe manager. With it, Claude and other MCP clients can search and read your recipes, and (in later releases) manage labels, shopping lists and meal plans.

> Not affiliated with or endorsed by RecipeSage. "RecipeSage" is used only to say what this connects to.

**Status:** early development (milestone 1 of the [roadmap](docs/ARCHITECTURE.md#roadmap)). Today it runs as a single-user **stdio** server with two read-only tools, `whoami` and `search_recipes`. The multi-user HTTP mode, where each person signs in with their own RecipeSage account through OAuth, is next.

## Quick start (stdio, single user)

Works with any RecipeSage instance, self-hosted or recipesage.com. Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/<owner>/recipesage-mcp && cd recipesage-mcp
cp .env.example .env    # then set RECIPESAGE_API_URL and your credentials
uv run recipesage-mcp
```

To use it from Claude Code:

```bash
claude mcp add recipesage -- uv run --directory /path/to/recipesage-mcp recipesage-mcp
```

All settings are environment variables, documented in [docs/configuration.md](docs/configuration.md). Accounts that sign in to RecipeSage only with Google or Apple have no password and can't use this yet.

## Documentation

- [Configuration](docs/configuration.md)
- [Architecture and roadmap](docs/ARCHITECTURE.md)
- [Design decisions](docs/decisions/)
- [Contributing](CONTRIBUTING.md) and [security policy](SECURITY.md)

## License

[MIT](LICENSE)
