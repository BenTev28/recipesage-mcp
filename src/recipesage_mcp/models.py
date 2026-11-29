"""Tool output models. Kept small: Claude reads these, so only include what helps answer a question."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .config import Settings

DESCRIPTION_PREVIEW_CHARS = 240


class UserInfo(BaseModel):
    id: str
    name: str
    handle: str | None = None
    email: str | None = None


class RecipeSummary(BaseModel):
    id: str
    title: str
    description: str | None = Field(default=None, description="First part of the description, if any")
    labels: list[str] = Field(default_factory=list)
    rating: int | None = None
    yield_: str | None = Field(default=None, serialization_alias="yield")
    total_time: str | None = None
    source: str | None = None
    owner: str | None = Field(default=None, description="Owner's name when the recipe belongs to someone else")
    link: str | None = Field(default=None, description="Link to the recipe in the RecipeSage web app")

    model_config = ConfigDict(serialize_by_alias=True)


class SearchResult(BaseModel):
    query: str
    total: int = Field(description="Total matching recipes")
    offset: int
    returned: int
    next_offset: int | None = Field(description="Pass as `offset` to get the next page; null when there are no more")
    recipes: list[RecipeSummary]


def _blank_to_none(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _preview(text: Any) -> str | None:
    value = _blank_to_none(text)
    if value is None or len(value) <= DESCRIPTION_PREVIEW_CHARS:
        return value
    return value[: DESCRIPTION_PREVIEW_CHARS - 1].rstrip() + "…"


def recipe_summary(raw: dict[str, Any], settings: Settings, my_user_id: str | None) -> RecipeSummary:
    return RecipeSummary(
        id=raw["id"],
        title=_blank_to_none(raw.get("title")) or "(untitled)",
        description=_preview(raw.get("description")),
        labels=_labels(raw),
        rating=raw.get("rating"),
        yield_=_blank_to_none(raw.get("yield")),
        total_time=_blank_to_none(raw.get("totalTime")),
        source=_blank_to_none(raw.get("source")),
        owner=_owner_name(raw, my_user_id),
        link=settings.recipe_link(raw["id"]),
    )


# Full recipe

NUTRITION_FIELDS = {
    "nutritionServingSize": "serving_size",
    "nutritionCalories": "calories",
    "nutritionTotalFat": "total_fat_g",
    "nutritionSaturatedFat": "saturated_fat_g",
    "nutritionTransFat": "trans_fat_g",
    "nutritionPolyunsaturatedFat": "polyunsaturated_fat_g",
    "nutritionMonounsaturatedFat": "monounsaturated_fat_g",
    "nutritionCholesterol": "cholesterol_mg",
    "nutritionSodium": "sodium_mg",
    "nutritionTotalCarbs": "total_carbs_g",
    "nutritionDietaryFiber": "dietary_fiber_g",
    "nutritionTotalSugars": "total_sugars_g",
    "nutritionAddedSugars": "added_sugars_g",
    "nutritionProtein": "protein_g",
    "nutritionVitaminD": "vitamin_d_mcg",
    "nutritionCalcium": "calcium_mg",
    "nutritionIron": "iron_mg",
    "nutritionPotassium": "potassium_mg",
    "nutritionOtherDetails": "other",
}


class RecipeRef(BaseModel):
    id: str
    title: str
    link: str | None = None


class Recipe(BaseModel):
    id: str
    title: str
    description: str | None = None
    yield_: str | None = Field(default=None, serialization_alias="yield")
    active_time: str | None = None
    total_time: str | None = None
    source: str | None = None
    source_url: str | None = None
    ingredients: str | None = Field(
        default=None, description="One ingredient per line; a line like [Heading] starts a section"
    )
    instructions: str | None = Field(default=None, description="One step per line; [Heading] lines start a section")
    notes: str | None = None
    labels: list[str] = Field(default_factory=list)
    rating: int | None = None
    last_made_at: str | None = None
    folder: str | None = None
    nutrition: dict[str, str | float] | None = Field(default=None, description="Only the values that are set")
    linked_recipes: list[RecipeRef] = Field(default_factory=list)
    image_count: int = 0
    owner: str | None = Field(default=None, description="Owner's name when the recipe belongs to someone else")
    link: str | None = None

    model_config = ConfigDict(serialize_by_alias=True)


def _labels(raw: dict[str, Any]) -> list[str]:
    return sorted(
        {rl["label"]["title"] for rl in raw.get("recipeLabels") or [] if (rl.get("label") or {}).get("title")},
        key=str.casefold,
    )


def _owner_name(raw: dict[str, Any], my_user_id: str | None) -> str | None:
    owner_id = raw.get("userId")
    if my_user_id is None or not owner_id or owner_id == my_user_id:
        return None
    user = raw.get("user") or {}
    return _blank_to_none(user.get("name")) or _blank_to_none(user.get("handle")) or "another user"


def full_recipe(raw: dict[str, Any], settings: Settings, my_user_id: str | None) -> Recipe:
    nutrition: dict[str, str | float] = {}
    for key, name in NUTRITION_FIELDS.items():
        value = raw.get(key)
        if isinstance(value, str):
            if value.strip():
                nutrition[name] = value.strip()
        elif isinstance(value, int | float) and not isinstance(value, bool):
            nutrition[name] = value
    linked = []
    for link in raw.get("recipeLinks") or []:
        target = link.get("linkedRecipe") or {}
        if target.get("id"):
            linked.append(
                RecipeRef(
                    id=target["id"],
                    title=_blank_to_none(target.get("title")) or "(untitled)",
                    link=settings.recipe_link(target["id"]),
                )
            )
    return Recipe(
        id=raw["id"],
        title=_blank_to_none(raw.get("title")) or "(untitled)",
        description=_blank_to_none(raw.get("description")),
        yield_=_blank_to_none(raw.get("yield")),
        active_time=_blank_to_none(raw.get("activeTime")),
        total_time=_blank_to_none(raw.get("totalTime")),
        source=_blank_to_none(raw.get("source")),
        source_url=_blank_to_none(raw.get("url")),
        ingredients=_blank_to_none(raw.get("ingredients")),
        instructions=_blank_to_none(raw.get("instructions")),
        notes=_blank_to_none(raw.get("notes")),
        labels=_labels(raw),
        rating=raw.get("rating"),
        last_made_at=raw.get("lastMadeAt"),
        folder=raw.get("folder"),
        nutrition=nutrition or None,
        linked_recipes=linked,
        image_count=len(raw.get("recipeImages") or []),
        owner=_owner_name(raw, my_user_id),
        link=settings.recipe_link(raw["id"]),
    )


class IngredientMatch(RecipeSummary):
    matched: list[str] = Field(default_factory=list, description="Which of the requested ingredients it contains")


class IngredientSearchResult(BaseModel):
    ingredients: list[str]
    total: int
    offset: int
    returned: int
    next_offset: int | None
    recipes: list[IngredientMatch]


# Labels


class LabelInfo(BaseModel):
    title: str
    recipe_count: int
    group: str | None = None


class LabelList(BaseModel):
    labels: list[LabelInfo]


# Shopping lists and meal plans


def _collaborators(raw: dict[str, Any]) -> list[str]:
    names = []
    for entry in raw.get("collaboratorUsers") or []:
        user = entry.get("user") or {}
        name = _blank_to_none(user.get("name")) or _blank_to_none(user.get("handle"))
        if name:
            names.append(name)
    return names


class SharedCollectionInfo(BaseModel):
    id: str
    title: str
    item_count: int
    owner: str | None = Field(default=None, description="Owner's name when someone else owns it")
    collaborators: list[str] = Field(default_factory=list)


def collection_info(raw: dict[str, Any], my_user_id: str | None) -> SharedCollectionInfo:
    return SharedCollectionInfo(
        id=raw["id"],
        title=_blank_to_none(raw.get("title")) or "(untitled)",
        item_count=int((raw.get("_count") or {}).get("items", 0)),
        owner=_owner_name(raw, my_user_id),
        collaborators=_collaborators(raw),
    )


class ShoppingListsResult(BaseModel):
    shopping_lists: list[SharedCollectionInfo]


class MealPlansResult(BaseModel):
    meal_plans: list[SharedCollectionInfo]


UNCATEGORIZED = "::uncategorized"


class ShoppingItem(BaseModel):
    id: str
    title: str
    completed: bool
    category: str | None = None
    recipe: str | None = Field(default=None, description="Title of the recipe it was added from, if any")


class ShoppingListDetail(BaseModel):
    id: str
    title: str
    remaining: int = Field(description="Items not yet checked off")
    completed: int = Field(description="Items checked off")
    items: list[ShoppingItem]
    omitted_completed: bool = Field(description="True when checked-off items were left out of `items`")


def shopping_item(raw: dict[str, Any]) -> ShoppingItem:
    category = raw.get("categoryTitle")
    recipe = raw.get("recipe") or {}
    return ShoppingItem(
        id=raw["id"],
        title=_blank_to_none(raw.get("title")) or "(blank)",
        completed=bool(raw.get("completed")),
        category=None if not category or category == UNCATEGORIZED else category,
        recipe=_blank_to_none(recipe.get("title")),
    )


class MealPlanItem(BaseModel):
    id: str
    date: str
    meal: str
    title: str
    notes: str | None = None
    recipe: RecipeRef | None = None


class MealPlanItems(BaseModel):
    meal_plan_id: str
    title: str
    start_date: str
    end_date: str
    items: list[MealPlanItem]


def meal_plan_item(raw: dict[str, Any], settings: Settings) -> MealPlanItem:
    recipe = raw.get("recipe") or {}
    return MealPlanItem(
        id=raw["id"],
        date=raw.get("scheduledDate") or "",
        meal=raw.get("meal") or "",
        title=_blank_to_none(raw.get("title")) or _blank_to_none(recipe.get("title")) or "(untitled)",
        notes=_blank_to_none(raw.get("notes")),
        recipe=RecipeRef(
            id=recipe["id"],
            title=_blank_to_none(recipe.get("title")) or "(untitled)",
            link=settings.recipe_link(recipe["id"]),
        )
        if recipe.get("id")
        else None,
    )
