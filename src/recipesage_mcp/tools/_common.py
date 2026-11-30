"""Helpers shared by tool modules."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from ..api import RecipeSageAuthError, RecipeSageError, RecipeSageNotFound
from ..recipe_edit import UnsafeUpdate

if TYPE_CHECKING:
    from mcp.server.mcpserver import Context

    from ..server import AppContext, UserScope

UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


MAX_PAGE = 50

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
#: Adds data; changes nothing that exists.
ADDITIVE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
#: Changes existing data in place (the old value is gone afterwards).
OVERWRITES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
#: Deletes data. Only registered with ENABLE_DELETE_TOOLS, and each call needs `confirm=true`.
DELETES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)

NOT_FOUND_RECIPE = "No recipe with that id is visible to this account."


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
    except UnsafeUpdate as exc:
        raise ToolError(str(exc)) from None
    except RecipeSageAuthError as exc:
        raise ToolError(f"{exc} (authentication)") from None
    except RecipeSageError as exc:
        raise ToolError(str(exc)) from None


def page_bounds(total: int, offset: int, limit: int) -> tuple[int, int, int | None]:
    """(start, end, next_offset) for slicing a fully-fetched result list."""
    end = min(offset + limit, total)
    return offset, end, (end if end < total else None)


def require_confirm(confirm: bool, what: str) -> None:
    """Deletes need an explicit `confirm=true`, so a model can't delete on a guess."""
    if not confirm:
        raise ToolError(f"Deleting {what} is permanent. Ask the user to confirm, then call again with confirm=true.")


async def own_recipe(scope: UserScope, recipe_id: str) -> dict[str, Any]:
    """Fetch a recipe the current user owns; refuse (as a ToolError) to touch anyone else's."""
    async with upstream_errors(not_found=NOT_FOUND_RECIPE):
        raw = await scope.client.get_recipe(recipe_id)
        my_id = await scope.my_user_id()
    if raw.get("userId") != my_id:
        owner = (raw.get("user") or {}).get("name") or "another user"
        raise ToolError(f"That recipe belongs to {owner}. Only its owner can change it.")
    return raw
