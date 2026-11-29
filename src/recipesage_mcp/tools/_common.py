"""Helpers shared by tool modules."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from ..api import RecipeSageAuthError, RecipeSageError

if TYPE_CHECKING:
    from mcp.server.mcpserver import Context

    from ..server import AppContext

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def app(ctx: Context[Any, Any]) -> AppContext:
    context: AppContext = ctx.request_context.lifespan_context
    return context


@asynccontextmanager
async def upstream_errors() -> AsyncIterator[None]:
    """Turn RecipeSage failures into ToolErrors the model can read. Messages are already redacted."""
    try:
        yield
    except RecipeSageAuthError as exc:
        raise ToolError(f"{exc} (authentication)") from None
    except RecipeSageError as exc:
        raise ToolError(str(exc)) from None
