"""Meal plan tools."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from ..models import MealPlanItems, MealPlansResult, collection_info, meal_plan_item
from ._common import ADDITIVE, DELETES, NOT_FOUND_RECIPE, READ_ONLY, UUID_PATTERN, app, require_confirm, upstream_errors

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext, UserScope

MealPlanId = Annotated[str, Field(pattern=UUID_PATTERN, description="The meal plan id (a UUID from an earlier result)")]
MAX_RANGE_DAYS = 93
MEAL_ORDER = {"breakfast": 0, "lunch": 1, "dinner": 2, "snacks": 3, "other": 4}
NOT_FOUND_PLAN = "No meal plan with that id is visible to this account."
MAX_NEW_ITEMS = 50


class NewMealPlanItem(BaseModel):
    date: Annotated[date, Field(description="Day to schedule it (YYYY-MM-DD)")]
    meal: Literal["breakfast", "lunch", "dinner", "snacks", "other"]
    recipe_id: Annotated[
        str | None, Field(pattern=UUID_PATTERN, description="A recipe to link; its title is used if no title is given")
    ] = None
    title: Annotated[str | None, Field(min_length=1, max_length=254, description="What's planned")] = None
    notes: Annotated[str | None, Field(max_length=10_000)] = None


class MealPlanChange(BaseModel):
    message: str
    meal_plan: MealPlanItems | None = Field(
        description="The plan for the affected dates afterwards (omitted when they span too long)"
    )


async def load_items(scope: UserScope, meal_plan_id: str, start: date, end: date) -> MealPlanItems:
    async with upstream_errors(not_found=NOT_FOUND_PLAN):
        meta, raw_items = await asyncio.gather(
            scope.client.get_meal_plan(meal_plan_id),
            scope.client.get_meal_plan_items_by_date_range(meal_plan_id, start.isoformat(), end.isoformat()),
        )
    items = [meal_plan_item(raw, scope.settings) for raw in raw_items]
    items.sort(key=lambda item: (item.date, MEAL_ORDER.get(item.meal.casefold(), 9), item.meal, item.title.casefold()))
    return MealPlanItems(
        meal_plan_id=meta["id"],
        title=meta.get("title") or "(untitled)",
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        items=items,
    )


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
        return await load_items(app(ctx), meal_plan_id, start_date, end)

    if not settings.enable_write_tools:
        return

    @server.tool(title="Add meal plan items", annotations=ADDITIVE)
    async def add_meal_plan_items(
        ctx: Context[Any, Any],
        meal_plan_id: MealPlanId,
        items: Annotated[list[NewMealPlanItem], Field(min_length=1, max_length=MAX_NEW_ITEMS)],
    ) -> MealPlanChange:
        """Schedule meals on a meal plan: each item needs a date, a meal, and a recipe_id or a title (or both)."""
        scope = app(ctx)
        body = []
        for item in items:
            title = (item.title or "").strip()
            if not title and item.recipe_id:
                async with upstream_errors(not_found=NOT_FOUND_RECIPE):
                    title = ((await scope.client.get_recipe(item.recipe_id)).get("title") or "").strip()
            if not title:
                raise ToolError(f"The {item.meal} on {item.date} needs a title or a recipe_id.")
            entry: dict[str, Any] = {
                "title": title[:254],
                "scheduledDate": item.date.isoformat(),
                "meal": item.meal,
                "recipeId": item.recipe_id,
            }
            if item.notes:
                entry["notes"] = item.notes
            body.append(entry)
        async with upstream_errors(not_found=NOT_FOUND_PLAN):
            await scope.client.create_meal_plan_items(meal_plan_id, body)
        return MealPlanChange(
            message=f"Added {len(body)} item(s).",
            meal_plan=await _affected(scope, meal_plan_id, [item.date for item in items]),
        )

    if not settings.enable_delete_tools:
        return

    @server.tool(title="Remove meal plan items", annotations=DELETES)
    async def remove_meal_plan_items(
        ctx: Context[Any, Any],
        meal_plan_id: MealPlanId,
        item_ids: Annotated[
            list[Annotated[str, Field(pattern=UUID_PATTERN)]],
            Field(min_length=1, max_length=100, description="Item ids from get_meal_plan_items"),
        ],
        confirm: Annotated[bool, Field(description="Must be true, after the user has confirmed")] = False,
    ) -> MealPlanChange:
        """Delete items from a meal plan. The linked recipes are not affected."""
        require_confirm(confirm, "meal plan items")
        scope = app(ctx)
        ids = list(dict.fromkeys(item_ids))
        async with upstream_errors(not_found=NOT_FOUND_PLAN):
            await scope.client.delete_meal_plan_items(meal_plan_id, ids)
        return MealPlanChange(message=f"Removed {len(ids)} item(s).", meal_plan=None)


async def _affected(scope: UserScope, meal_plan_id: str, dates: list[date]) -> MealPlanItems | None:
    start, end = min(dates), max(dates)
    if (end - start).days >= MAX_RANGE_DAYS:
        return None
    return await load_items(scope, meal_plan_id, start, end)
