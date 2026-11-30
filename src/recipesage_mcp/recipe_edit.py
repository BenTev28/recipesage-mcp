"""Building `createRecipe` and `updateRecipe` bodies.

`updateRecipe` replaces the whole recipe: any field left out of the body is cleared, `labelIds` replaces the
label set, and omitting `imageIds` or `linkedRecipeIds` drops the images or links. Every recipe update in
this project goes through `update_body`, which starts from the recipe as RecipeSage returned it, carries
every field over, and then applies only the requested changes.

If RecipeSage returns a recipe field this module doesn't know, `update_body` refuses rather than guess:
a newer RecipeSage might have added data that a blind update would silently erase.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

TEXT_FIELDS = (
    "title",
    "description",
    "yield",
    "activeTime",
    "totalTime",
    "source",
    "url",
    "notes",
    "ingredients",
    "instructions",
)
NUTRITION_NUMBER_FIELDS = (
    "nutritionCalories",
    "nutritionTotalFat",
    "nutritionSaturatedFat",
    "nutritionTransFat",
    "nutritionPolyunsaturatedFat",
    "nutritionMonounsaturatedFat",
    "nutritionCholesterol",
    "nutritionSodium",
    "nutritionTotalCarbs",
    "nutritionDietaryFiber",
    "nutritionTotalSugars",
    "nutritionAddedSugars",
    "nutritionProtein",
    "nutritionVitaminD",
    "nutritionCalcium",
    "nutritionIron",
    "nutritionPotassium",
)
NUTRITION_TEXT_FIELDS = ("nutritionServingSize", "nutritionOtherDetails")
SCALAR_FIELDS = ("rating", "folder", "lastMadeAt", *NUTRITION_TEXT_FIELDS, *NUTRITION_NUMBER_FIELDS)
RELATION_FIELDS = ("labelIds", "imageIds", "linkedRecipeIds")

#: Every field an update body carries, besides `id`.
EDITABLE_FIELDS = frozenset((*TEXT_FIELDS, *SCALAR_FIELDS, *RELATION_FIELDS))

#: Fields of a `getRecipe` response and how they're handled. Anything else makes `update_body` refuse.
_RELATION_SOURCES = {"recipeLabels": "labelIds", "recipeImages": "imageIds", "recipeLinks": "linkedRecipeIds"}
_READ_ONLY = frozenset({"id", "userId", "fromUserId", "createdAt", "updatedAt", "user", "fromUser"})
KNOWN_RECIPE_KEYS = frozenset((*TEXT_FIELDS, *SCALAR_FIELDS, *_RELATION_SOURCES, *_READ_ONLY))

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


class UnsafeUpdate(Exception):
    """The update can't be done without risking data loss. `str()` is safe to show."""


def _date_only(value: Any) -> str | None:
    """`lastMadeAt` comes back as a timestamp but must be sent as `YYYY-MM-DD`."""
    if value is None:
        return None
    if isinstance(value, str) and _DATE.match(value):
        return value[:10]
    raise UnsafeUpdate("The recipe's 'last made' date is in an unexpected format, so it wasn't changed.")


def current_fields(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The editable state of a recipe from `getRecipe`, as `updateRecipe` fields. Refuses unknown fields."""
    unknown = sorted(set(raw) - KNOWN_RECIPE_KEYS)
    if unknown:
        raise UnsafeUpdate(
            "This RecipeSage version returns recipe fields this connector doesn't know "
            f"({', '.join(unknown)}). Changing the recipe could erase them, so nothing was changed. "
            "Update recipesage-mcp."
        )
    fields: dict[str, Any] = {name: raw.get(name) or "" for name in TEXT_FIELDS}
    for name in SCALAR_FIELDS:
        fields[name] = raw.get(name)
    fields["folder"] = raw.get("folder") or "main"
    fields["lastMadeAt"] = _date_only(raw.get("lastMadeAt"))
    fields["labelIds"] = _ids(
        raw, "recipeLabels", lambda item: item.get("labelId") or (item.get("label") or {}).get("id")
    )
    images = sorted(raw.get("recipeImages") or [], key=lambda item: item.get("order", 0))
    fields["imageIds"] = [item["imageId"] for item in images if item.get("imageId")]
    fields["linkedRecipeIds"] = _ids(raw, "recipeLinks", lambda item: (item.get("linkedRecipe") or {}).get("id"))
    return fields


def _ids(raw: Mapping[str, Any], key: str, pick: Any) -> list[str]:
    ids: list[str] = []
    for item in raw.get(key) or []:
        value = pick(item)
        if not value:
            raise UnsafeUpdate(f"The recipe's {key} came back in an unexpected shape, so nothing was changed.")
        if value not in ids:
            ids.append(value)
    return ids


def _check_changes(changes: Mapping[str, Any]) -> None:
    unknown = set(changes) - EDITABLE_FIELDS
    if unknown:
        raise ValueError(f"not editable recipe fields: {sorted(unknown)}")


def update_body(raw: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    """A complete `updateRecipe` body: the recipe as it is, with only `changes` applied."""
    _check_changes(changes)
    body = {"id": raw["id"], **current_fields(raw), **changes}
    if not str(body["title"]).strip():
        raise UnsafeUpdate("A recipe needs a title.")
    return body


def create_body(fields: Mapping[str, Any]) -> dict[str, Any]:
    """A complete `createRecipe` body: blanks for everything not given. RecipeSage requires `rating` present."""
    _check_changes(fields)
    body: dict[str, Any] = {name: "" for name in TEXT_FIELDS}
    body.update(rating=None, folder="main", labelIds=[], imageIds=[])
    body.update(fields)
    if not str(body["title"]).strip():
        raise UnsafeUpdate("A recipe needs a title.")
    return body


def changed_fields(before: Mapping[str, Any], body: Mapping[str, Any]) -> list[str]:
    """Names of fields whose value differs between a recipe's current state and an update body."""
    current = current_fields(before)
    return [name for name in sorted(EDITABLE_FIELDS) if current.get(name) != body.get(name)]
