"""Recipe tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.mcpserver import Context
from pydantic import Field

from ..models import (
    IngredientMatch,
    IngredientSearchResult,
    Recipe,
    SearchResult,
    full_recipe,
    recipe_summary,
)
from ._common import MAX_PAGE, READ_ONLY, UUID_PATTERN, app, page_bounds, upstream_errors

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext

RecipeId = Annotated[str, Field(pattern=UUID_PATTERN, description="The recipe id (a UUID from an earlier result)")]
Limit = Annotated[int, Field(ge=1, le=MAX_PAGE, description="Results per page")]
Offset = Annotated[int, Field(ge=0, description="Results to skip, from a previous next_offset")]
IncludeFriends = Annotated[bool, Field(description="Also include recipes that friends share with this user")]


def register(server: MCPServer[AppContext], settings: Settings) -> None:
    @server.tool(title="Search recipes", annotations=READ_ONLY)
    async def search_recipes(
        ctx: Context[Any, Any],
        query: Annotated[str, Field(min_length=1, max_length=255, description="Words to search for in recipes")],
        labels: Annotated[
            list[str] | None, Field(description="Only recipes with these label titles (see label_match)")
        ] = None,
        label_match: Annotated[
            Literal["all", "any"], Field(description="With several labels: require all of them, or any one")
        ] = "all",
        include_friends: IncludeFriends = False,
        folder: Annotated[
            Literal["main", "inbox"],
            Field(description="'main' is the recipe collection; 'inbox' holds received recipes"),
        ] = "main",
        limit: Limit = 20,
        offset: Offset = 0,
    ) -> SearchResult:
        """Search the user's RecipeSage recipes by text (title, ingredients, instructions, notes and more).

        Results are ranked by relevance and paged. Each result has a short summary and, when configured,
        a link to open the recipe in RecipeSage. Use get_recipe for ingredients and instructions.
        """
        context = app(ctx)
        async with upstream_errors():
            data = await context.client.search_recipes(
                query,
                folder=folder,
                labels=labels or None,
                label_intersection=(label_match == "all") if labels else None,
                include_all_friends=include_friends or None,
            )
            my_id = await context.my_user_id() if include_friends else None
        recipes = data["recipes"]
        start, end, next_offset = page_bounds(len(recipes), offset, limit)
        return SearchResult(
            query=query,
            total=int(data.get("totalCount", len(recipes))),
            offset=offset,
            returned=max(end - start, 0),
            next_offset=next_offset,
            recipes=[recipe_summary(r, context.settings, my_id) for r in recipes[start:end]],
        )

    @server.tool(title="Find recipes by ingredients", annotations=READ_ONLY)
    async def find_recipes_by_ingredients(
        ctx: Context[Any, Any],
        ingredients: Annotated[
            list[str],
            Field(min_length=1, max_length=20, description="Ingredients to look for, e.g. ['chicken', 'lemon']"),
        ],
        include_friends: IncludeFriends = False,
        limit: Limit = 20,
        offset: Offset = 0,
    ) -> IngredientSearchResult:
        """Find recipes that use any of the given ingredients, best matches (most ingredients matched) first.

        Useful for "what can I make with…" questions. Each result lists which of the ingredients it matched.
        """
        cleaned = [i.strip() for i in ingredients if i.strip()]
        context = app(ctx)
        async with upstream_errors():
            results = await context.client.search_recipes_by_ingredients(
                cleaned, include_all_friends=include_friends or None
            )
            my_id = await context.my_user_id() if include_friends else None
        start, end, next_offset = page_bounds(len(results), offset, limit)
        page = []
        for result in results[start:end]:
            summary = recipe_summary(result["recipe"], context.settings, my_id)
            page.append(IngredientMatch(**summary.model_dump(), matched=list(result.get("matchedTerms") or [])))
        return IngredientSearchResult(
            ingredients=cleaned,
            total=len(results),
            offset=offset,
            returned=len(page),
            next_offset=next_offset,
            recipes=page,
        )

    @server.tool(title="Get recipe", annotations=READ_ONLY)
    async def get_recipe(ctx: Context[Any, Any], recipe_id: RecipeId) -> Recipe:
        """Get one recipe in full: ingredients, instructions, notes, times, yield, labels, nutrition and links.

        Works for the user's own recipes and for recipes friends share with them.
        """
        context = app(ctx)
        async with upstream_errors(not_found="No recipe with that id is visible to this account."):
            raw = await context.client.get_recipe(recipe_id)
            my_id = await context.my_user_id()
        return full_recipe(raw, context.settings, my_id)
