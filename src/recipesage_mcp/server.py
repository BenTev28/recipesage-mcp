"""MCP server assembly: settings + RecipeSage client + tools."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from mcp.server.mcpserver import MCPServer

from . import __version__
from .api import RecipeSageClient
from .config import Settings
from .tools import register_tools

INSTRUCTIONS = """\
Access to the signed-in user's RecipeSage recipe collection (an unofficial connector).
Find recipes with search_recipes (text) or find_recipes_by_ingredients, then get_recipe for the full recipe.
Results are paged; follow next_offset only when the user needs more.
Shopping lists and meal plans: list_* tools return ids for get_shopping_list and get_meal_plan_items.
Each recipe includes a web link when the server has one configured; offer it when the user wants to open a recipe.
"""


@dataclass
class AppContext:
    """Per-process state available to tools via `ctx.request_context.lifespan_context`."""

    settings: Settings
    client: RecipeSageClient
    _my_user_id: str | None = field(default=None, repr=False)

    async def my_user_id(self) -> str:
        if self._my_user_id is None:
            me = await self.client.get_me()
            self._my_user_id = str(me["id"])
        return self._my_user_id


ClientFactory = Callable[[Settings], RecipeSageClient]


def build_server(settings: Settings, client_factory: ClientFactory) -> MCPServer[AppContext]:
    @asynccontextmanager
    async def lifespan(_: MCPServer[AppContext]) -> AsyncIterator[AppContext]:
        client = client_factory(settings)
        try:
            yield AppContext(settings=settings, client=client)
        finally:
            await client.aclose()

    server: MCPServer[AppContext] = MCPServer(
        name="recipesage-mcp",
        title="RecipeSage (unofficial)",
        instructions=INSTRUCTIONS,
        version=__version__,
        lifespan=lifespan,
        log_level=settings.log_level,
    )
    register_tools(server, settings)
    return server
