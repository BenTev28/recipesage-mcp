"""Recipe tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.mcpserver import Context
from pydantic import Field

from ..models import SearchResult, recipe_summary
from ._common import READ_ONLY, app, upstream_errors

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext

MAX_PAGE = 50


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
        include_friends: Annotated[
            bool, Field(description="Also search recipes that friends share with this user")
        ] = False,
        folder: Annotated[
            Literal["main", "inbox"],
            Field(description="'main' is the recipe collection; 'inbox' holds received recipes"),
        ] = "main",
        limit: Annotated[int, Field(ge=1, le=MAX_PAGE, description="Results per page")] = 20,
        offset: Annotated[int, Field(ge=0, description="Results to skip, from a previous next_offset")] = 0,
    ) -> SearchResult:
        """Search the user's RecipeSage recipes by text (title, ingredients, instructions, notes and more).

        Results are ranked by relevance and paged. Each result has a short summary and, when configured,
        a link to open the recipe in RecipeSage.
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
        total = int(data.get("totalCount", len(recipes)))
        page = recipes[offset : offset + limit]
        next_offset = offset + len(page)
        return SearchResult(
            query=query,
            total=total,
            offset=offset,
            returned=len(page),
            next_offset=next_offset if next_offset < len(recipes) else None,
            recipes=[recipe_summary(r, context.settings, my_id) for r in page],
        )
