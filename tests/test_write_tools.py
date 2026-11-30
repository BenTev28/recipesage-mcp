"""Write tools, through the MCP protocol with RecipeSage mocked: request shapes, safety checks, feature flags."""

from __future__ import annotations

import json
from typing import Any

from mcp import Client
import pytest
import respx

from recipesage_mcp.api import RecipeSageClient
from recipesage_mcp.config import Settings
from recipesage_mcp.recipe_edit import update_body
from recipesage_mcp.server import build_server
from recipesage_mcp.stdio_auth import StaticTokenProvider

from .conftest import API, FRIEND_ID, ME_ID, make_recipe
from .test_recipe_edit import IMG1, IMG2, L1, L2, LINKED, RID, full_raw

V2 = f"{API}/compat/v2"
NEW_ID = "77777777-7777-4777-8777-777777777777"
LIST_ID = "55555555-5555-4555-8555-555555555555"
PLAN_ID = "66666666-6666-4666-8666-666666666666"
ITEM1, ITEM2 = "88888888-8888-4888-8888-888888888888", "99999999-9999-4999-8999-999999999999"
READ_TOOLS = {
    "whoami",
    "search_recipes",
    "find_recipes_by_ingredients",
    "get_recipe",
    "list_labels",
    "list_shopping_lists",
    "get_shopping_list",
    "list_meal_plans",
    "get_meal_plan_items",
}
WRITE_TOOLS = {
    "create_recipe",
    "import_recipe_from_url",
    "update_recipe",
    "add_labels_to_recipe",
    "remove_labels_from_recipe",
    "add_shopping_list_items",
    "add_recipe_to_shopping_list",
    "check_off_shopping_list_items",
    "add_meal_plan_items",
}
DELETE_TOOLS = {"delete_recipe", "remove_shopping_list_items", "remove_meal_plan_items"}


def make_server(settings: Settings, **flags: bool):
    return build_server(
        settings.model_copy(update=flags),
        lambda s: RecipeSageClient(s.api_base, StaticTokenProvider("static-token-xyz")),
    )


@pytest.fixture
def server(settings):
    return make_server(settings, enable_delete_tools=True)


@pytest.fixture
def mock() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{V2}/users/getMe").respond(json={"id": ME_ID, "name": "Me"})
        yield router


async def call(server, name: str, args: dict[str, Any]) -> Any:
    async with Client(server) as client:
        return await client.call_tool(name, args)


def body(route: respx.Route, index: int = -1) -> Any:
    return json.loads(route.calls[index].request.content)


def error_text(result: Any) -> str:
    assert result.is_error
    return str(result.content[0].text)


# Feature flags


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({"enable_write_tools": False}, READ_TOOLS),
        ({}, READ_TOOLS | WRITE_TOOLS),
        ({"enable_delete_tools": True}, READ_TOOLS | WRITE_TOOLS | DELETE_TOOLS),
        ({"enable_write_tools": False, "enable_delete_tools": True}, READ_TOOLS),
    ],
)
async def test_flags_decide_which_tools_exist(settings, flags, expected) -> None:
    async with Client(make_server(settings, **flags)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        instructions = client.instructions or ""
    assert set(tools) == expected
    for name in expected - READ_TOOLS:
        annotations = tools[name].annotations
        assert annotations is not None
        assert annotations.read_only_hint is False
    for name in expected & DELETE_TOOLS:
        assert tools[name].annotations.destructive_hint is True
        assert "confirm" in tools[name].input_schema["properties"]
    assert ("confirm=true" in instructions) == bool(expected & DELETE_TOOLS)
    if "update_recipe" in tools:
        assert tools["update_recipe"].annotations.destructive_hint is True
        assert tools["create_recipe"].annotations.destructive_hint is False


# update_recipe


async def test_update_sends_whole_recipe_with_one_change(server, mock: respx.MockRouter) -> None:
    raw = full_raw()
    after = {**raw, "notes": "Better the next day."}
    mock.get(f"{V2}/recipes/getRecipe").mock(
        side_effect=[respx.MockResponse(200, json=raw), respx.MockResponse(200, json=after)]
    )
    update = mock.post(f"{V2}/recipes/updateRecipe").respond(json={"id": RID})
    result = await call(server, "update_recipe", {"recipe_id": RID, "notes": "Better the next day."})
    assert not result.is_error, result.content[0].text
    sent = body(update)
    assert sent == update_body(raw, {"notes": "Better the next day."})
    assert sent["labelIds"] == [L1, L2]
    assert sent["imageIds"] == [IMG1, IMG2]
    assert sent["linkedRecipeIds"] == [LINKED]
    assert sent["nutritionCalories"] == raw["nutritionCalories"]
    data = result.structured_content
    assert data["action"] == "updated"
    assert data["changed"] == ["notes"]
    assert data["recipe"]["notes"] == "Better the next day."


async def test_update_maps_names_and_clears_rating(server, mock: respx.MockRouter) -> None:
    raw = full_raw()
    mock.get(f"{V2}/recipes/getRecipe").respond(json=raw)
    update = mock.post(f"{V2}/recipes/updateRecipe").respond(json={"id": RID})
    result = await call(
        server,
        "update_recipe",
        {"recipe_id": RID, "rating": 0, "recipe_yield": "6 servings", "source_url": "", "last_made_at": "2026-11-01"},
    )
    assert not result.is_error, result.content[0].text
    sent = body(update)
    assert sent["rating"] is None
    assert sent["yield"] == "6 servings"
    assert sent["url"] == ""
    assert sent["lastMadeAt"] == "2026-11-01"
    assert sorted(result.structured_content["changed"]) == ["last_made_at", "rating", "recipe_yield", "source_url"]


async def test_update_refuses_friends_recipe(server, mock: respx.MockRouter) -> None:
    friend = make_recipe(RID, "Stew", user_id=FRIEND_ID)
    friend["user"]["name"] = "Friend"
    mock.get(f"{V2}/recipes/getRecipe").respond(json=friend)
    update = mock.post(f"{V2}/recipes/updateRecipe").respond(json={"id": RID})
    result = await call(server, "update_recipe", {"recipe_id": RID, "title": "Mine now"})
    assert "belongs to Friend" in error_text(result)
    assert not update.called


async def test_update_needs_a_change_and_skips_no_ops(server, mock: respx.MockRouter) -> None:
    raw = full_raw()
    mock.get(f"{V2}/recipes/getRecipe").respond(json=raw)
    update = mock.post(f"{V2}/recipes/updateRecipe").respond(json={"id": RID})
    assert "Nothing to change" in error_text(await call(server, "update_recipe", {"recipe_id": RID}))
    result = await call(server, "update_recipe", {"recipe_id": RID, "notes": raw["notes"]})
    assert result.structured_content["action"] == "unchanged"
    assert not update.called


async def test_update_refuses_unknown_upstream_field(server, mock: respx.MockRouter) -> None:
    raw = {**full_raw(), "servingsScale": 2}
    mock.get(f"{V2}/recipes/getRecipe").respond(json=raw)
    update = mock.post(f"{V2}/recipes/updateRecipe").respond(json={"id": RID})
    text = error_text(await call(server, "update_recipe", {"recipe_id": RID, "notes": "x"}))
    assert "servingsScale" in text
    assert "nothing was changed" in text
    assert not update.called


# create / import


async def test_create_resolves_and_creates_labels(server, mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/labels/getLabels").respond(json=[{"id": L1, "title": "Dinner"}])
    create_label = mock.post(f"{V2}/labels/createLabel").respond(json={"id": L2, "title": "quick"})
    create = mock.post(f"{V2}/recipes/createRecipe").respond(json={"id": NEW_ID})
    mock.get(f"{V2}/recipes/getRecipe").respond(json=make_recipe(NEW_ID, "Toast"))
    result = await call(
        server,
        "create_recipe",
        {"title": "Toast", "ingredients": "bread", "labels": ["dinner", "quick", "Quick"], "recipe_yield": "1"},
    )
    assert not result.is_error, result.content[0].text
    assert body(create_label) == {"title": "quick", "labelGroupId": None}
    assert create_label.call_count == 1
    sent = body(create)
    assert sent["labelIds"] == [L1, L2]
    assert sent["rating"] is None
    assert sent["yield"] == "1"
    assert sent["imageIds"] == []
    data = result.structured_content
    assert data["action"] == "created"
    assert data["notes"] == ["New labels created: quick"]
    assert data["recipe"]["id"] == NEW_ID


async def test_import_from_url(server, mock: respx.MockRouter) -> None:
    clip = mock.post(f"{API}/clip").respond(
        json={
            "title": " Lemon Cake ",
            "ingredients": "2 lemons\nflour",
            "instructions": "Bake.",
            "description": "",
            "nutritionCalories": 300,
            "nutritionSodium": None,
            "imageURL": "https://cdn.example.com/cake.jpg",
            "rating": 5,
        }
    )
    image = mock.post(f"{V2}/images/createRecipeImageFromUrl").respond(json={"id": IMG1, "location": "x"})
    create = mock.post(f"{V2}/recipes/createRecipe").respond(json={"id": NEW_ID})
    mock.get(f"{V2}/recipes/getRecipe").respond(json=make_recipe(NEW_ID, "Lemon Cake"))
    result = await call(server, "import_recipe_from_url", {"url": "https://example.com/cake"})
    assert not result.is_error, result.content[0].text
    assert body(clip) == {"url": "https://example.com/cake"}
    assert body(image) == {"url": "https://cdn.example.com/cake.jpg"}
    sent = body(create)
    assert sent["title"] == "Lemon Cake"
    assert sent["url"] == "https://example.com/cake"
    assert sent["imageIds"] == [IMG1]
    assert sent["nutritionCalories"] == 300
    assert "nutritionSodium" not in sent
    assert sent["rating"] is None  # a site's rating isn't the user's
    assert sent["folder"] == "main"


async def test_import_keeps_recipe_when_image_fails(server, mock: respx.MockRouter) -> None:
    mock.post(f"{API}/clip").respond(json={"title": "Cake", "ingredients": "flour", "imageURL": "https://x.example/i"})
    mock.post(f"{V2}/images/createRecipeImageFromUrl").respond(500, json={"message": "fetch failed"})
    create = mock.post(f"{V2}/recipes/createRecipe").respond(json={"id": NEW_ID})
    mock.get(f"{V2}/recipes/getRecipe").respond(json=make_recipe(NEW_ID, "Cake"))
    result = await call(server, "import_recipe_from_url", {"url": "https://example.com/cake"})
    assert not result.is_error
    assert body(create)["imageIds"] == []
    assert "without it" in result.structured_content["notes"][0]


async def test_import_with_nothing_found_saves_nothing(server, mock: respx.MockRouter) -> None:
    mock.post(f"{API}/clip").respond(json={"title": "Some blog", "imageURL": ""})
    create = mock.post(f"{V2}/recipes/createRecipe").respond(json={"id": NEW_ID})
    assert "couldn't find a recipe" in error_text(
        await call(server, "import_recipe_from_url", {"url": "https://example.com/x"})
    )
    assert not create.called
    result = await call(server, "import_recipe_from_url", {"url": "file:///etc/passwd"})
    assert result.is_error
    assert not create.called


# labels


async def test_add_and_remove_labels_keep_the_rest(server, mock: respx.MockRouter) -> None:
    raw = full_raw()  # labels: dinner (L1), soup (L2)
    mock.get(f"{V2}/recipes/getRecipe").respond(json=raw)
    new_label = "ffffffff-ffff-4fff-8fff-fffffffffff0"
    mock.get(f"{V2}/labels/getLabels").respond(json=[{"id": L1, "title": "dinner"}, {"id": L2, "title": "soup"}])
    mock.post(f"{V2}/labels/createLabel").respond(json={"id": new_label})
    update = mock.post(f"{V2}/recipes/updateRecipe").respond(json={"id": RID})

    result = await call(server, "add_labels_to_recipe", {"recipe_id": RID, "labels": ["Soup", "winter"]})
    assert not result.is_error, result.content[0].text
    sent = body(update)
    assert sent["labelIds"] == [L1, L2, new_label]
    assert sent == update_body(raw, {"labelIds": [L1, L2, new_label]})

    result = await call(server, "remove_labels_from_recipe", {"recipe_id": RID, "labels": ["DINNER", "nope"]})
    assert not result.is_error, result.content[0].text
    sent = body(update)
    assert sent["labelIds"] == [L2]
    assert sent["imageIds"] == [IMG1, IMG2]
    assert result.structured_content["notes"] == ["Not on this recipe: nope"]


# delete_recipe


async def test_delete_needs_confirm_and_ownership(server, mock: respx.MockRouter) -> None:
    delete = mock.post(f"{V2}/recipes/deleteRecipe").respond(json="ok")
    get = mock.get(f"{V2}/recipes/getRecipe")
    text = error_text(await call(server, "delete_recipe", {"recipe_id": RID}))
    assert "confirm=true" in text
    assert not delete.called and not get.called

    get.respond(json=make_recipe(RID, "Stew", user_id=FRIEND_ID))
    assert "belongs to" in error_text(await call(server, "delete_recipe", {"recipe_id": RID, "confirm": True}))
    assert not delete.called

    get.respond(json=make_recipe(RID, "Stew"))
    result = await call(server, "delete_recipe", {"recipe_id": RID, "confirm": True})
    assert result.structured_content == {"deleted": RID, "title": "Stew"}
    assert body(delete) == {"id": RID}


# shopping lists


@pytest.fixture
def shopping(mock: respx.MockRouter) -> respx.MockRouter:
    mock.get(f"{V2}/shoppingLists/getShoppingList").respond(json={"id": LIST_ID, "title": "Groceries"})
    mock.get(f"{V2}/shoppingLists/getShoppingListItems").respond(
        json=[{"id": ITEM1, "title": "milk", "completed": False, "categoryTitle": "::uncategorized"}]
    )
    return mock


async def test_add_items_and_check_off(server, shopping: respx.MockRouter) -> None:
    create = shopping.post(f"{V2}/shoppingLists/createShoppingListItems").respond(json={"reference": NEW_ID})
    result = await call(server, "add_shopping_list_items", {"shopping_list_id": LIST_ID, "items": [" milk ", "eggs"]})
    assert not result.is_error, result.content[0].text
    assert body(create) == {
        "shoppingListId": LIST_ID,
        "items": [{"title": "milk", "recipeId": None}, {"title": "eggs", "recipeId": None}],
    }
    assert result.structured_content["shopping_list"]["title"] == "Groceries"

    update = shopping.post(f"{V2}/shoppingLists/updateShoppingListItems").respond(json={"reference": NEW_ID})
    result = await call(
        server, "check_off_shopping_list_items", {"shopping_list_id": LIST_ID, "item_ids": [ITEM1, ITEM2, ITEM1]}
    )
    assert body(update) == {
        "shoppingListId": LIST_ID,
        "items": [{"id": ITEM1, "completed": True}, {"id": ITEM2, "completed": True}],
    }
    assert result.structured_content["message"] == "Checked off 2 item(s)."


async def test_add_recipe_ingredients(server, shopping: respx.MockRouter) -> None:
    shopping.get(f"{V2}/recipes/getRecipe").respond(
        json=make_recipe(RID, "Soup", ingredients="[Base]\n4 tomatoes\n\n1 tsp salt\n  1 onion  \n[Top]\nwater")
    )
    create = shopping.post(f"{V2}/shoppingLists/createShoppingListItems").respond(json={"reference": NEW_ID})
    result = await call(
        server,
        "add_recipe_to_shopping_list",
        {"shopping_list_id": LIST_ID, "recipe_id": RID, "skip": ["SALT", "water"]},
    )
    assert not result.is_error, result.content[0].text
    assert body(create)["items"] == [
        {"title": "4 tomatoes", "recipeId": RID},
        {"title": "1 onion", "recipeId": RID},
    ]
    assert result.structured_content["message"] == "Added 2 ingredient(s) from Soup."


async def test_remove_items_needs_confirm(server, shopping: respx.MockRouter) -> None:
    delete = shopping.post(f"{V2}/shoppingLists/deleteShoppingListItems").respond(json={"reference": NEW_ID})
    args = {"shopping_list_id": LIST_ID, "item_ids": [ITEM1]}
    assert "confirm=true" in error_text(await call(server, "remove_shopping_list_items", args))
    assert not delete.called
    result = await call(server, "remove_shopping_list_items", {**args, "confirm": True})
    assert not result.is_error
    assert body(delete) == {"shoppingListId": LIST_ID, "ids": [ITEM1]}


async def test_missing_list_is_a_clear_error(server, mock: respx.MockRouter) -> None:
    mock.post(f"{V2}/shoppingLists/createShoppingListItems").respond(404, json={"message": "Not found"})
    text = error_text(await call(server, "add_shopping_list_items", {"shopping_list_id": LIST_ID, "items": ["x"]}))
    assert text.endswith(": No shopping list with that id is visible to this account.")


# meal plans


async def test_add_meal_plan_items(server, mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/recipes/getRecipe").respond(json=make_recipe(RID, "Soup"))
    create = mock.post(f"{V2}/mealPlans/createMealPlanItems").respond(json={"reference": NEW_ID})
    mock.get(f"{V2}/mealPlans/getMealPlan").respond(json={"id": PLAN_ID, "title": "Week"})
    items_route = mock.get(f"{V2}/mealPlans/getMealPlanItemsByDateRange").respond(json=[])
    result = await call(
        server,
        "add_meal_plan_items",
        {
            "meal_plan_id": PLAN_ID,
            "items": [
                {"date": "2030-01-08", "meal": "dinner", "recipe_id": RID},
                {"date": "2030-01-10", "meal": "lunch", "title": "Leftovers", "notes": "use the soup"},
            ],
        },
    )
    assert not result.is_error, result.content[0].text
    assert body(create) == {
        "mealPlanId": PLAN_ID,
        "items": [
            {"title": "Soup", "scheduledDate": "2030-01-08", "meal": "dinner", "recipeId": RID},
            {
                "title": "Leftovers",
                "scheduledDate": "2030-01-10",
                "meal": "lunch",
                "recipeId": None,
                "notes": "use the soup",
            },
        ],
    }
    params = items_route.calls.last.request.url.params
    assert (params["startDate"], params["endDate"]) == ("2030-01-08", "2030-01-10")
    assert result.structured_content["meal_plan"]["title"] == "Week"


async def test_meal_plan_item_needs_title_or_recipe(server, mock: respx.MockRouter) -> None:
    create = mock.post(f"{V2}/mealPlans/createMealPlanItems").respond(json={"reference": NEW_ID})
    result = await call(
        server, "add_meal_plan_items", {"meal_plan_id": PLAN_ID, "items": [{"date": "2030-01-08", "meal": "dinner"}]}
    )
    assert "needs a title or a recipe_id" in error_text(result)
    assert not create.called


async def test_remove_meal_plan_items(server, mock: respx.MockRouter) -> None:
    delete = mock.post(f"{V2}/mealPlans/deleteMealPlanItems").respond(json={"reference": NEW_ID})
    args = {"meal_plan_id": PLAN_ID, "item_ids": [ITEM1, ITEM2]}
    assert "confirm=true" in error_text(await call(server, "remove_meal_plan_items", args))
    result = await call(server, "remove_meal_plan_items", {**args, "confirm": True})
    assert not result.is_error
    assert body(delete) == {"mealPlanId": PLAN_ID, "ids": [ITEM1, ITEM2]}
