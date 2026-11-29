"""Read tools, through the MCP protocol with RecipeSage mocked."""

from __future__ import annotations

from typing import Any

from mcp import Client
import pytest
import respx

from recipesage_mcp.api import RecipeSageClient
from recipesage_mcp.server import build_server
from recipesage_mcp.stdio_auth import StaticTokenProvider

from .conftest import API, FRIEND_ID, ME_ID, WEB, make_recipe

V2 = f"{API}/compat/v2"
RID = "33333333-3333-4333-8333-333333333333"
LINKED = "44444444-4444-4444-8444-444444444444"
LIST_ID = "55555555-5555-4555-8555-555555555555"
PLAN_ID = "66666666-6666-4666-8666-666666666666"


@pytest.fixture
def mock() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{V2}/users/getMe").respond(json={"id": ME_ID, "name": "Me"})
        yield router


@pytest.fixture
def server(settings):
    return build_server(settings, lambda s: RecipeSageClient(s.api_base, StaticTokenProvider("static-token-xyz")))


async def call(server, name: str, args: dict[str, Any]) -> Any:
    async with Client(server) as client:
        return await client.call_tool(name, args)


def user(user_id: str, name: str) -> dict[str, Any]:
    return {"id": user_id, "name": name, "handle": None, "enableProfile": False, "profileImages": []}


async def test_get_recipe_full(server, mock: respx.MockRouter) -> None:
    raw = make_recipe(
        RID,
        "Soup",
        ingredients="[Base]\n2 tomatoes\n1 onion",
        instructions="Chop.\nSimmer.",
        notes="",
        url="https://example.com/soup",
        recipeLabels=[{"label": {"title": "dinner"}}],
        recipeImages=[{"id": "i1", "order": 0, "imageId": "i1", "image": {"id": "i1", "location": "x"}}],
        recipeLinks=[{"id": "l1", "linkedRecipe": {"id": LINKED, "title": "Bread"}}],
        nutritionCalories=250,
        nutritionProtein=0,
        nutritionSodium=None,
        nutritionServingSize="",
    )
    route = mock.get(f"{V2}/recipes/getRecipe").respond(json=raw)
    result = await call(server, "get_recipe", {"recipe_id": RID})
    assert not result.is_error
    data = result.structured_content
    assert route.calls.last.request.url.params["id"] == RID
    assert data["ingredients"] == "[Base]\n2 tomatoes\n1 onion"
    assert data["notes"] is None
    assert data["source_url"] == "https://example.com/soup"
    assert data["nutrition"] == {"calories": 250, "protein_g": 0}
    assert data["linked_recipes"] == [{"id": LINKED, "title": "Bread", "link": f"{WEB}/#/recipe/{LINKED}"}]
    assert data["image_count"] == 1
    assert data["owner"] is None
    assert data["link"] == f"{WEB}/#/recipe/{RID}"


async def test_get_recipe_friend_owner_and_not_found(server, mock: respx.MockRouter) -> None:
    friend = make_recipe(RID, "Stew", user_id=FRIEND_ID, user=user(FRIEND_ID, "Friend"))
    mock.get(f"{V2}/recipes/getRecipe").mock(
        side_effect=[
            respx.MockResponse(200, json=friend),
            respx.MockResponse(404, json={"message": "Recipe not found", "data": {"stack": "secret internals"}}),
        ]
    )
    assert (await call(server, "get_recipe", {"recipe_id": RID})).structured_content["owner"] == "Friend"
    missing = await call(server, "get_recipe", {"recipe_id": RID})
    assert missing.is_error
    assert "No recipe with that id" in missing.content[0].text
    assert "internals" not in missing.content[0].text


async def test_get_recipe_rejects_bad_id_without_calling_upstream(server, mock: respx.MockRouter) -> None:
    route = mock.get(f"{V2}/recipes/getRecipe").respond(json={})
    result = await call(server, "get_recipe", {"recipe_id": "../users/deleteUser"})
    assert result.is_error
    assert not route.called


async def test_find_by_ingredients(server, mock: respx.MockRouter) -> None:
    results = [
        {"recipe": make_recipe(f"r{i}", f"R{i}"), "matchedTerms": ["onion", "garlic"][: 2 - i % 2]} for i in range(3)
    ]
    route = mock.post(f"{V2}/recipes/searchRecipesByIngredients").respond(json={"results": results})
    result = (
        await call(server, "find_recipes_by_ingredients", {"ingredients": [" onion ", "garlic", ""], "limit": 2})
    ).structured_content
    assert route.calls.last.request.content == b'{"ingredients":["onion","garlic"]}'
    assert result["total"] == 3
    assert result["next_offset"] == 2
    assert result["recipes"][0]["matched"] == ["onion", "garlic"]
    assert result["recipes"][0]["link"] == f"{WEB}/#/recipe/r0"


async def test_list_labels(server, mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/labels/getLabels").respond(
        json=[
            {"id": "a", "title": "soup", "labelGroup": None, "_count": {"recipeLabels": 3}},
            {"id": "b", "title": "Dinner", "labelGroup": {"title": "Meal"}, "_count": {"recipeLabels": 7}},
        ]
    )
    result = (await call(server, "list_labels", {})).structured_content
    assert result["labels"] == [
        {"title": "Dinner", "recipe_count": 7, "group": "Meal"},
        {"title": "soup", "recipe_count": 3, "group": None},
    ]


async def test_shopping_lists(server, mock: respx.MockRouter) -> None:
    lists = [
        {"id": LIST_ID, "userId": ME_ID, "user": user(ME_ID, "Me"), "title": "Groceries", "_count": {"items": 3},
         "collaboratorUsers": [{"user": user(FRIEND_ID, "Friend")}]},
        {"id": "x", "userId": FRIEND_ID, "user": user(FRIEND_ID, "Friend"), "title": "Party", "_count": {"items": 0},
         "collaboratorUsers": []},
    ]  # fmt: skip
    mock.get(f"{V2}/shoppingLists/getShoppingLists").respond(json=lists)
    result = (await call(server, "list_shopping_lists", {})).structured_content
    assert result["shopping_lists"] == [
        {"id": LIST_ID, "title": "Groceries", "item_count": 3, "owner": None, "collaborators": ["Friend"]},
        {"id": "x", "title": "Party", "item_count": 0, "owner": "Friend", "collaborators": []},
    ]


async def test_get_shopping_list_hides_completed_by_default(server, mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/shoppingLists/getShoppingList").respond(json={"id": LIST_ID, "title": "Groceries"})
    items_route = mock.get(f"{V2}/shoppingLists/getShoppingListItems").respond(
        json=[
            {"id": "1", "title": "milk", "completed": False, "categoryTitle": "Dairy", "recipe": None},
            {"id": "2", "title": "tomatoes", "completed": True, "categoryTitle": "Produce", "recipe": None},
            {"id": "3", "title": "onion", "completed": False, "categoryTitle": "::uncategorized",
             "recipe": {"id": RID, "title": "Soup"}},
        ]
    )  # fmt: skip
    result = (await call(server, "get_shopping_list", {"shopping_list_id": LIST_ID})).structured_content
    assert items_route.calls.last.request.url.params["shoppingListId"] == LIST_ID
    assert result["remaining"] == 2
    assert result["completed"] == 1
    assert result["omitted_completed"] is True
    assert [(i["title"], i["category"], i["recipe"]) for i in result["items"]] == [
        ("milk", "Dairy", None),
        ("onion", None, "Soup"),
    ]
    full = (
        await call(server, "get_shopping_list", {"shopping_list_id": LIST_ID, "include_completed": True})
    ).structured_content
    assert [i["title"] for i in full["items"]] == ["milk", "onion", "tomatoes"]
    assert full["omitted_completed"] is False


async def test_meal_plan_items(server, mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/mealPlans/getMealPlan").respond(json={"id": PLAN_ID, "title": "Week"})
    route = mock.get(f"{V2}/mealPlans/getMealPlanItemsByDateRange").respond(
        json=[
            {"id": "b", "title": "", "notes": "", "scheduledDate": "2026-12-01", "meal": "dinner",
             "recipe": {"id": RID, "title": "Soup"}},
            {"id": "a", "title": "Oats", "notes": "with berries", "scheduledDate": "2026-12-01", "meal": "breakfast",
             "recipe": None},
        ]
    )  # fmt: skip
    result = (
        await call(server, "get_meal_plan_items", {"meal_plan_id": PLAN_ID, "start_date": "2026-11-30"})
    ).structured_content
    params = route.calls.last.request.url.params
    assert (params["startDate"], params["endDate"]) == ("2026-11-30", "2026-12-06")
    assert result["end_date"] == "2026-12-06"
    assert [(i["meal"], i["title"]) for i in result["items"]] == [("breakfast", "Oats"), ("dinner", "Soup")]
    assert result["items"][1]["recipe"]["link"] == f"{WEB}/#/recipe/{RID}"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"start_date": "2026-12-05", "end_date": "2026-12-01"}, "before start_date"),
        ({"start_date": "2026-01-01", "end_date": "2026-12-31"}, "at most"),
    ],
)
async def test_meal_plan_range_validation(server, mock: respx.MockRouter, args, message) -> None:
    result = await call(server, "get_meal_plan_items", {"meal_plan_id": PLAN_ID, **args})
    assert result.is_error
    assert message in result.content[0].text
