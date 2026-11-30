"""Tool registration. Each module exposes `register(server, settings)`.

Feature flags decide which groups are registered at all, so a disabled tool is invisible to clients
rather than present-but-refusing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import labels, meal_plans, recipes, shopping, users

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext


def register_tools(server: MCPServer[AppContext], settings: Settings) -> None:
    users.register(server, settings)
    recipes.register(server, settings)
    labels.register(server, settings)
    shopping.register(server, settings)
    meal_plans.register(server, settings)
