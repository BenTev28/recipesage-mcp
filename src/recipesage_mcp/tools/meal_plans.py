"""Meal plan tools."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import TYPE_CHECKING, Annotated, Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..models import MealPlanItems, MealPlansResult, collection_info, meal_plan_item
from ._common import READ_ONLY, UUID_PATTERN, app, upstream_errors

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext

MealPlanId = Annotated[str, Field(pattern=UUID_PATTERN, description="The meal plan id (a UUID from an earlier result)")]
MAX_RANGE_DAYS = 93
MEAL_ORDER = {"breakfast": 0, "lunch": 1, "dinner": 2, "snacks": 3, "other": 4}


def register(server: MCPServer[AppContext], settings: Settings) -> None:
    @server.tool(title="List meal plans", annotations=READ_ONLY)
    async def list_meal_plans(ctx: Context[Any, Any]) -> MealPlansResult:
        """List the meal plans this user owns or collaborates on, with item counts."""
        context = app(ctx)
        async with upstream_errors():
            raw, my_id = await asyncio.gather(context.client.get_meal_plans(), context.my_user_id())
        plans = [collection_info(item, my_id) for item in raw]
        plans.sort(key=lambda item: item.title.casefold())
        return MealPlansResult(meal_plans=plans)

    @server.tool(title="Get meal plan items", annotations=READ_ONLY)
    async def get_meal_plan_items(
        ctx: Context[Any, Any],
        meal_plan_id: MealPlanId,
        start_date: Annotated[date, Field(description="First day to include (YYYY-MM-DD), in the user's local date")],
        end_date: Annotated[
            date | None, Field(description="Last day to include (YYYY-MM-DD). Defaults to start_date + 6 days.")
        ] = None,
    ) -> MealPlanItems:
        """Show what's planned on a meal plan between two dates, in date and meal order."""
        end = end_date or start_date + timedelta(days=6)
        if end < start_date:
            raise ToolError("end_date is before start_date.")
        if (end - start_date).days >= MAX_RANGE_DAYS:
            raise ToolError(f"Ask for at most {MAX_RANGE_DAYS} days at a time.")
        context = app(ctx)
        async with upstream_errors(not_found="No meal plan with that id is visible to this account."):
            meta, raw_items = await asyncio.gather(
                context.client.get_meal_plan(meal_plan_id),
                context.client.get_meal_plan_items_by_date_range(meal_plan_id, start_date.isoformat(), end.isoformat()),
            )
        items = [meal_plan_item(raw, context.settings) for raw in raw_items]
        items.sort(
            key=lambda item: (item.date, MEAL_ORDER.get(item.meal.casefold(), 9), item.meal, item.title.casefold())
        )
        return MealPlanItems(
            meal_plan_id=meta["id"],
            title=meta.get("title") or "(untitled)",
            start_date=start_date.isoformat(),
            end_date=end.isoformat(),
            items=items,
        )
