"""Shopping list tools."""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Annotated, Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from ..models import ShoppingListDetail, ShoppingListsResult, collection_info, shopping_item
from ._common import (
    ADDITIVE,
    DELETES,
    NOT_FOUND_RECIPE,
    READ_ONLY,
    UUID_PATTERN,
    app,
    require_confirm,
    upstream_errors,
)
from .recipes import RecipeId

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext, UserScope

ShoppingListId = Annotated[
    str, Field(pattern=UUID_PATTERN, description="The shopping list id (a UUID from an earlier result)")
]
ItemIds = Annotated[
    list[Annotated[str, Field(pattern=UUID_PATTERN)]],
    Field(min_length=1, max_length=100, description="Item ids from get_shopping_list"),
]
NOT_FOUND_LIST = "No shopping list with that id is visible to this account."
MAX_ITEMS = 100
SECTION_HEADING = re.compile(r"^\[.*\]$")


class ShoppingListChange(BaseModel):
    message: str
    shopping_list: ShoppingListDetail = Field(description="The list afterwards (unchecked items)")


def ingredient_lines(text: str | None) -> list[str]:
    """Shopping items from a recipe's ingredients: one per line, without blank lines and [Section] headings."""
    lines = (line.strip() for line in (text or "").splitlines())
    return [line[:254] for line in lines if line and not SECTION_HEADING.match(line)]


async def load_list(scope: UserScope, shopping_list_id: str, include_completed: bool = False) -> ShoppingListDetail:
    async with upstream_errors(not_found=NOT_FOUND_LIST):
        meta, raw_items = await asyncio.gather(
            scope.client.get_shopping_list(shopping_list_id),
            scope.client.get_shopping_list_items(shopping_list_id),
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
        return await load_list(app(ctx), shopping_list_id, include_completed)

    if not settings.enable_write_tools:
        return

    @server.tool(title="Add shopping list items", annotations=ADDITIVE)
    async def add_shopping_list_items(
        ctx: Context[Any, Any],
        shopping_list_id: ShoppingListId,
        items: Annotated[
            list[Annotated[str, Field(min_length=1, max_length=254)]],
            Field(min_length=1, max_length=MAX_ITEMS, description="Items to add, e.g. ['2 lemons', 'milk']"),
        ],
    ) -> ShoppingListChange:
        """Add items to a shopping list the user owns or collaborates on."""
        titles = [title.strip() for title in items if title.strip()]
        if not titles:
            raise ToolError("Nothing to add.")
        scope = app(ctx)
        async with upstream_errors(not_found=NOT_FOUND_LIST):
            await scope.client.create_shopping_list_items(
                shopping_list_id, [{"title": title, "recipeId": None} for title in titles]
            )
        return ShoppingListChange(
            message=f"Added {len(titles)} item(s).", shopping_list=await load_list(scope, shopping_list_id)
        )

    @server.tool(title="Add recipe to shopping list", annotations=ADDITIVE)
    async def add_recipe_to_shopping_list(
        ctx: Context[Any, Any],
        shopping_list_id: ShoppingListId,
        recipe_id: RecipeId,
        skip: Annotated[
            list[Annotated[str, Field(min_length=1, max_length=100)]] | None,
            Field(description="Leave out ingredient lines containing any of these words, e.g. ['salt', 'water']"),
        ] = None,
    ) -> ShoppingListChange:
        """Put a recipe's ingredients on a shopping list, one item per ingredient line, linked to the recipe."""
        scope = app(ctx)
        async with upstream_errors(not_found=NOT_FOUND_RECIPE):
            recipe = await scope.client.get_recipe(recipe_id)
        words = [word.strip().casefold() for word in skip or [] if word.strip()]
        lines = [
            line for line in ingredient_lines(recipe.get("ingredients")) if not any(w in line.casefold() for w in words)
        ]
        if not lines:
            raise ToolError("That recipe has no ingredients to add (after skipping).")
        if len(lines) > MAX_ITEMS:
            raise ToolError(f"That recipe has more than {MAX_ITEMS} ingredient lines; add them in parts.")
        async with upstream_errors(not_found=NOT_FOUND_LIST):
            await scope.client.create_shopping_list_items(
                shopping_list_id, [{"title": line, "recipeId": recipe_id} for line in lines]
            )
        title = recipe.get("title") or "the recipe"
        return ShoppingListChange(
            message=f"Added {len(lines)} ingredient(s) from {title}.",
            shopping_list=await load_list(scope, shopping_list_id),
        )

    @server.tool(
        title="Check off shopping list items", annotations=ADDITIVE.model_copy(update={"idempotent_hint": True})
    )
    async def check_off_shopping_list_items(
        ctx: Context[Any, Any],
        shopping_list_id: ShoppingListId,
        item_ids: ItemIds,
        completed: Annotated[bool, Field(description="true checks items off; false puts them back on the list")] = True,
    ) -> ShoppingListChange:
        """Mark shopping list items as bought (or un-check them). Items stay on the list, checked."""
        scope = app(ctx)
        ids = list(dict.fromkeys(item_ids))
        async with upstream_errors(not_found=NOT_FOUND_LIST):
            await scope.client.update_shopping_list_items(
                shopping_list_id, [{"id": item_id, "completed": completed} for item_id in ids]
            )
        verb = "Checked off" if completed else "Un-checked"
        return ShoppingListChange(
            message=f"{verb} {len(ids)} item(s).", shopping_list=await load_list(scope, shopping_list_id)
        )

    if not settings.enable_delete_tools:
        return

    @server.tool(title="Remove shopping list items", annotations=DELETES)
    async def remove_shopping_list_items(
        ctx: Context[Any, Any],
        shopping_list_id: ShoppingListId,
        item_ids: ItemIds,
        confirm: Annotated[bool, Field(description="Must be true, after the user has confirmed")] = False,
    ) -> ShoppingListChange:
        """Delete items from a shopping list. To mark items as bought, use check_off_shopping_list_items instead."""
        require_confirm(confirm, "shopping list items")
        scope = app(ctx)
        ids = list(dict.fromkeys(item_ids))
        async with upstream_errors(not_found=NOT_FOUND_LIST):
            await scope.client.delete_shopping_list_items(shopping_list_id, ids)
        return ShoppingListChange(
            message=f"Removed {len(ids)} item(s).", shopping_list=await load_list(scope, shopping_list_id)
        )
