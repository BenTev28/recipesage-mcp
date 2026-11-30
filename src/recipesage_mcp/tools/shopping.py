"""Shopping list tools."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated, Any

from mcp.server.mcpserver import Context
from pydantic import Field

from ..models import ShoppingListDetail, ShoppingListsResult, collection_info, shopping_item
from ._common import READ_ONLY, UUID_PATTERN, app, upstream_errors

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext

ShoppingListId = Annotated[
    str, Field(pattern=UUID_PATTERN, description="The shopping list id (a UUID from an earlier result)")
]


def register(server: MCPServer[AppContext], settings: Settings) -> None:
    @server.tool(title="List shopping lists", annotations=READ_ONLY)
    async def list_shopping_lists(ctx: Context[Any, Any]) -> ShoppingListsResult:
        """List the shopping lists this user owns or collaborates on, with item counts."""
        context = app(ctx)
        async with upstream_errors():
            raw, my_id = await asyncio.gather(context.client.get_shopping_lists(), context.my_user_id())
        lists = [collection_info(item, my_id) for item in raw]
        lists.sort(key=lambda item: item.title.casefold())
        return ShoppingListsResult(shopping_lists=lists)

    @server.tool(title="Get shopping list", annotations=READ_ONLY)
    async def get_shopping_list(
        ctx: Context[Any, Any],
        shopping_list_id: ShoppingListId,
        include_completed: Annotated[bool, Field(description="Also return items already checked off")] = False,
    ) -> ShoppingListDetail:
        """Show the items on a shopping list, grouped by category (unchecked items only, unless asked)."""
        context = app(ctx)
        async with upstream_errors(not_found="No shopping list with that id is visible to this account."):
            meta, raw_items = await asyncio.gather(
                context.client.get_shopping_list(shopping_list_id),
                context.client.get_shopping_list_items(shopping_list_id),
            )
        items = [shopping_item(raw) for raw in raw_items]
        completed = sum(1 for item in items if item.completed)
        shown = items if include_completed else [item for item in items if not item.completed]
        shown.sort(
            key=lambda item: (
                item.completed,
                item.category is None,
                (item.category or "").casefold(),
                item.title.casefold(),
            )
        )
        return ShoppingListDetail(
            id=meta["id"],
            title=meta.get("title") or "(untitled)",
            remaining=len(items) - completed,
            completed=completed,
            items=shown,
            omitted_completed=not include_completed and completed > 0,
        )
