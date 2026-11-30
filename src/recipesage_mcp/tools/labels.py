"""Label tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context

from ..models import LabelInfo, LabelList
from ._common import READ_ONLY, app, upstream_errors

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext


def register(server: MCPServer[AppContext], settings: Settings) -> None:
    @server.tool(title="List labels", annotations=READ_ONLY)
    async def list_labels(ctx: Context[Any, Any]) -> LabelList:
        """List the user's recipe labels (tags) with how many recipes have each, sorted by title.

        Use the titles with search_recipes' `labels` filter.
        """
        async with upstream_errors():
            raw = await app(ctx).client.get_labels()
        labels = [
            LabelInfo(
                title=label["title"],
                recipe_count=int((label.get("_count") or {}).get("recipeLabels", 0)),
                group=(label.get("labelGroup") or {}).get("title"),
            )
            for label in raw
            if label.get("title")
        ]
        labels.sort(key=lambda label: label.title.casefold())
        return LabelList(labels=labels)
