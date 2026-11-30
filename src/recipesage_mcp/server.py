"""MCP server assembly: settings + RecipeSage client + tools."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

import anyio
from mcp.server.mcpserver import MCPServer

from . import __version__
from .api import RecipeSageClient
from .config import Settings
from .tools import register_tools

if TYPE_CHECKING:
    from mcp.server.mcpserver import Context

    from .oauth.provider import RecipeSageOAuthProvider

INSTRUCTIONS = """\
Access to the signed-in user's RecipeSage recipe collection (an unofficial connector).
Find recipes with search_recipes (text) or find_recipes_by_ingredients, then get_recipe for the full recipe.
Results are paged; follow next_offset only when the user needs more.
Shopping lists and meal plans: list_* tools return ids for get_shopping_list and get_meal_plan_items.
Each recipe includes a web link when the server has one configured; offer it when the user wants to open a recipe.
"""

WRITE_INSTRUCTIONS = """\
Changes are saved to the user's RecipeSage immediately. Make only the changes the user asked for.
update_recipe changes just the fields you pass; read the recipe first when editing part of a text field.
Only the owner of a recipe can change it; friends' recipes are read-only.
"""

DELETE_INSTRUCTIONS = """\
Deleting is permanent: confirm with the user in the conversation before calling a delete tool with confirm=true.
"""


def instructions(settings: Settings) -> str:
    text = INSTRUCTIONS
    if settings.enable_write_tools:
        text += WRITE_INSTRUCTIONS
        if settings.enable_delete_tools:
            text += DELETE_INSTRUCTIONS
    return text


class UserScope(Protocol):
    """What a tool call works with: settings, a client acting as the current user, and that user's id."""

    settings: Settings
    client: RecipeSageClient

    async def my_user_id(self) -> str: ...


@dataclass
class AppContext:
    """Per-process state available to tools via `ctx.request_context.lifespan_context`.

    In stdio mode it is itself the (single) user scope. In http mode `resolve` maps each tool call to the
    signed-in user's scope; `client` is then only the shared connection pool.
    """

    settings: Settings
    client: RecipeSageClient
    resolve: Callable[[Context[Any, Any]], UserScope] | None = None
    _my_user_id: str | None = field(default=None, repr=False)

    async def my_user_id(self) -> str:
        if self._my_user_id is None:
            me = await self.client.get_me()
            self._my_user_id = str(me["id"])
        return self._my_user_id

    def scope(self, ctx: Context[Any, Any]) -> UserScope:
        return self if self.resolve is None else self.resolve(ctx)


ClientFactory = Callable[[Settings], RecipeSageClient]


def build_server(
    settings: Settings,
    client_factory: ClientFactory,
    *,
    oauth: RecipeSageOAuthProvider | None = None,
) -> MCPServer[AppContext]:
    """Build the MCP server. With `oauth` (http mode) it also serves OAuth endpoints and the sign-in page."""

    @asynccontextmanager
    async def lifespan(_: MCPServer[AppContext]) -> AsyncIterator[AppContext]:
        client = client_factory(settings)
        try:
            if oauth is None:
                yield AppContext(settings=settings, client=client)
                return
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(oauth.run_maintenance)
                yield AppContext(settings=settings, client=client, resolve=oauth.scope_for)
                tasks.cancel_scope.cancel()
        finally:
            await client.aclose()

    server: MCPServer[AppContext] = MCPServer(
        name="recipesage-mcp",
        title="RecipeSage (unofficial)",
        instructions=instructions(settings),
        version=__version__,
        lifespan=lifespan,
        log_level=settings.log_level,
        auth_server_provider=oauth,
        auth=oauth.auth_settings() if oauth is not None else None,
    )
    register_tools(server, settings)
    if oauth is not None:
        oauth.install_routes(server)
    return server
