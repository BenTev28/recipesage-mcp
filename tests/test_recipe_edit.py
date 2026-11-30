"""The update-merge helper: an update must carry every field it doesn't change."""

from __future__ import annotations

from typing import Any

import pytest

from recipesage_mcp.recipe_edit import (
    EDITABLE_FIELDS,
    NUTRITION_NUMBER_FIELDS,
    UnsafeUpdate,
    changed_fields,
    create_body,
    current_fields,
    update_body,
)

from .conftest import make_recipe

RID = "33333333-3333-4333-8333-333333333333"
L1, L2 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
IMG1, IMG2 = "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
LINKED = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"

# Property names of RecipeSage's updateRecipe body (OpenAPI spec, v4.1.0). If RecipeSage adds a field,
# the helper refuses updates (unknown field in getRecipe) until it is taught the new field.
UPDATE_SCHEMA_FIELDS = {
    "id", "title", "description", "yield", "activeTime", "totalTime", "source", "url", "notes", "ingredients",
    "instructions", "rating", "folder", "labelIds", "imageIds", "lastMadeAt", "linkedRecipeIds",
    "nutritionServingSize", "nutritionOtherDetails", *NUTRITION_NUMBER_FIELDS,
}  # fmt: skip


def full_raw() -> dict[str, Any]:
    """A recipe as getRecipe returns it, with every field set to something distinctive."""
    nutrition: dict[str, Any] = {name: float(i + 1) for i, name in enumerate(NUTRITION_NUMBER_FIELDS)}
    nutrition["nutritionProtein"] = 0  # zero must survive (not be treated as missing)
    return make_recipe(
        RID,
        "Soup",
        description="A soup.",
        **{"yield": "4 servings"},
        activeTime="10 minutes",
        totalTime="1 hour",
        source="Grandma",
        url="https://example.com/soup",
        notes="Freezes well.",
        ingredients="[Base]\n2 tomatoes",
        instructions="Simmer.",
        rating=4,
        folder="inbox",
        lastMadeAt="2026-03-04T00:00:00.000Z",
        nutritionServingSize="1 bowl",
        nutritionOtherDetails="per bowl",
        **nutrition,
        recipeLabels=[
            {"id": "rl1", "labelId": L1, "recipeId": RID, "label": {"id": L1, "title": "dinner"}},
            {"id": "rl2", "labelId": L2, "recipeId": RID, "label": {"id": L2, "title": "soup"}},
        ],
        recipeImages=[
            {"id": "ri2", "order": 1, "imageId": IMG2, "image": {"id": IMG2, "location": "x"}},
            {"id": "ri1", "order": 0, "imageId": IMG1, "image": {"id": IMG1, "location": "y"}},
        ],
        recipeLinks=[{"id": "k1", "linkedRecipe": {"id": LINKED, "title": "Bread"}}],
    )


def test_round_trip_keeps_everything() -> None:
    raw = full_raw()
    body = update_body(raw, {})
    assert set(body) == UPDATE_SCHEMA_FIELDS
    for name in ("title", "description", "yield", "activeTime", "totalTime", "source", "url", "notes"):
        assert body[name] == raw[name]
    assert body["ingredients"] == raw["ingredients"]
    assert body["rating"] == 4
    assert body["folder"] == "inbox"
    assert body["lastMadeAt"] == "2026-03-04"  # timestamp → date, as updateRecipe requires
    assert body["labelIds"] == [L1, L2]
    assert body["imageIds"] == [IMG1, IMG2]  # in display order
    assert body["linkedRecipeIds"] == [LINKED]
    for name in NUTRITION_NUMBER_FIELDS:
        assert body[name] == raw[name]
    assert body["nutritionProtein"] == 0
    assert body["nutritionServingSize"] == "1 bowl"
    assert changed_fields(raw, body) == []


def test_change_one_field_only() -> None:
    raw = full_raw()
    body = update_body(raw, {"notes": "Better the next day."})
    unchanged = update_body(raw, {})
    assert body["notes"] == "Better the next day."
    assert {k: v for k, v in body.items() if k != "notes"} == {k: v for k, v in unchanged.items() if k != "notes"}
    assert changed_fields(raw, body) == ["notes"]


def test_minimal_recipe_round_trip() -> None:
    raw = make_recipe(RID, "Plain")  # no notes, nutrition, links or ingredients keys
    body = update_body(raw, {})
    assert body["notes"] == ""
    assert body["ingredients"] == ""
    assert body["labelIds"] == body["imageIds"] == body["linkedRecipeIds"] == []
    assert body["nutritionCalories"] is None
    assert body["lastMadeAt"] is None
    assert changed_fields(raw, body) == []


def test_unknown_upstream_field_refuses() -> None:
    raw = full_raw()
    raw["nutritionVitaminB12"] = 3
    with pytest.raises(UnsafeUpdate, match="nutritionVitaminB12"):
        update_body(raw, {"notes": "x"})


def test_unexpected_relation_shape_refuses() -> None:
    raw = full_raw()
    raw["recipeLabels"] = [{"id": "rl1", "label": {}}]
    with pytest.raises(UnsafeUpdate):
        update_body(raw, {})
    raw = full_raw()
    raw["lastMadeAt"] = "yesterday"
    with pytest.raises(UnsafeUpdate):
        update_body(raw, {})


def test_label_id_from_nested_label() -> None:
    raw = full_raw()
    raw["recipeLabels"] = [{"id": "rl1", "label": {"id": L2, "title": "soup"}}]
    assert current_fields(raw)["labelIds"] == [L2]


def test_rejects_non_editable_change_and_blank_title() -> None:
    with pytest.raises(ValueError):
        update_body(full_raw(), {"userId": "someone-else"})
    with pytest.raises(UnsafeUpdate):
        update_body(full_raw(), {"title": "  "})


def test_create_body_has_required_fields() -> None:
    body = create_body({"title": "New"})
    assert body["rating"] is None  # createRecipe requires rating present
    assert body["folder"] == "main"
    assert body["labelIds"] == body["imageIds"] == []
    assert set(body) <= EDITABLE_FIELDS
    with pytest.raises(UnsafeUpdate):
        create_body({"title": ""})


def test_spec_list_matches_helper() -> None:
    assert UPDATE_SCHEMA_FIELDS - {"id"} == EDITABLE_FIELDS
