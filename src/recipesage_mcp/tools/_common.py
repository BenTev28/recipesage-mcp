"""Helpers shared by tool modules."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from ..api import RecipeSageAuthError, RecipeSageError, RecipeSageNotFound

if TYPE_CHECKING:
    from mcp.server.mcpserver import Context

    from ..server import AppContext, UserScope

UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


MAX_PAGE = 50

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def app(ctx: Context[Any, Any]) -> UserScope:
    """The current user's scope: settings, a RecipeSage client acting as them, and their user id."""
    context: AppContext = ctx.request_context.lifespan_context
    return context.scope(ctx)


@asynccontextmanager
async def upstream_errors(not_found: str | None = None) -> AsyncIterator[None]:
    """Turn RecipeSage failures into ToolErrors the model can read. Messages are already redacted."""
    try:
        yield
    except RecipeSageNotFound as exc:
        raise ToolError(not_found or str(exc)) from None
    except RecipeSageAuthError as exc:
        raise ToolError(f"{exc} (authentication)") from None
    except RecipeSageError as exc:
        raise ToolError(str(exc)) from None


def page_bounds(total: int, offset: int, limit: int) -> tuple[int, int, int | None]:
    """(start, end, next_offset) for slicing a fully-fetched result list."""
    end = min(offset + limit, total)
    return offset, end, (end if end < total else None)
