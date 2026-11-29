"""Account tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context

from ..models import UserInfo
from ._common import READ_ONLY, app, upstream_errors

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext


def register(server: MCPServer[AppContext], settings: Settings) -> None:
    @server.tool(title="Who am I", annotations=READ_ONLY)
    async def whoami(ctx: Context[Any, Any]) -> UserInfo:
        """Show which RecipeSage account this connector is signed in as."""
        async with upstream_errors():
            me = await app(ctx).client.get_me()
        return UserInfo(id=str(me["id"]), name=me.get("name") or "", handle=me.get("handle"), email=me.get("email"))
