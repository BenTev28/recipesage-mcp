"""Tool registration. Each module exposes `register(server, settings)`.

Feature flags decide which tools are registered at all, so a disabled tool is invisible to clients
rather than present-but-refusing. `ENABLE_WRITE_TOOLS` adds tools that create or change data;
`ENABLE_DELETE_TOOLS` adds delete tools, and only together with write tools.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import labels, meal_plans, recipe_writes, recipes, shopping, users

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext


def register_tools(server: MCPServer[AppContext], settings: Settings) -> None:
    users.register(server, settings)
    recipes.register(server, settings)
    if settings.enable_write_tools:
        recipe_writes.register(server, settings)
    labels.register(server, settings)
    shopping.register(server, settings)
    meal_plans.register(server, settings)
