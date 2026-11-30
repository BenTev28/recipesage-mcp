"""End-to-end through the MCP protocol, using the SDK's in-process client."""

from __future__ import annotations

from mcp import Client
import pytest
import respx

from recipesage_mcp.api import RecipeSageClient
from recipesage_mcp.server import build_server
from recipesage_mcp.stdio_auth import StaticTokenProvider

from .conftest import API, FRIEND_ID, ME_ID, WEB, make_recipe

V2 = f"{API}/compat/v2"


@pytest.fixture
def mock() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
def server(settings):
    return build_server(settings, lambda s: RecipeSageClient(s.api_base, StaticTokenProvider("static-token-xyz")))


async def test_lists_tools_with_read_only_hints(settings) -> None:
    read_only = settings.model_copy(update={"enable_write_tools": False})
    server = build_server(read_only, lambda s: RecipeSageClient(s.api_base, StaticTokenProvider("static-token-xyz")))
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {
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
    for tool in tools.values():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
    props = tools["search_recipes"].input_schema["properties"]
    assert props["limit"]["maximum"] == 50


async def test_whoami(server, mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/users/getMe").respond(
        json={"id": ME_ID, "name": "Test User", "handle": "tester", "email": "t@example.com"}
    )
    async with Client(server) as client:
        result = await client.call_tool("whoami", {})
    assert not result.is_error
    assert result.structured_content == {"id": ME_ID, "name": "Test User", "handle": "tester", "email": "t@example.com"}


async def test_search_pages_and_links(server, mock: respx.MockRouter) -> None:
    recipes = [make_recipe(f"r{i}", f"Recipe {i}") for i in range(5)]
    recipes[0]["recipeLabels"] = [{"label": {"title": "soup"}}, {"label": {"title": "Dinner"}}]
    recipes[0]["description"] = "x" * 1000
    mock.post(f"{V2}/recipes/searchRecipes").respond(json={"recipes": recipes, "totalCount": 5})
    async with Client(server) as client:
        first = (await client.call_tool("search_recipes", {"query": "recipe", "limit": 2})).structured_content
        last = (
            await client.call_tool("search_recipes", {"query": "recipe", "limit": 2, "offset": 4})
        ).structured_content
    assert first["total"] == 5
    assert first["returned"] == 2
    assert first["next_offset"] == 2
    top = first["recipes"][0]
    assert top["labels"] == ["Dinner", "soup"]
    assert top["link"] == f"{WEB}/#/recipe/r0"
    assert len(top["description"]) <= 240
    assert top["owner"] is None
    assert last["returned"] == 1
    assert last["next_offset"] is None


async def test_search_with_friends_marks_owner(server, mock: respx.MockRouter) -> None:
    friend_recipe = make_recipe("f1", "Friend's stew", user_id=FRIEND_ID)
    friend_recipe["user"] = {
        "id": FRIEND_ID,
        "name": "Friend",
        "handle": None,
        "enableProfile": True,
        "profileImages": [],
    }
    route = mock.post(f"{V2}/recipes/searchRecipes").respond(
        json={"recipes": [make_recipe("m1", "My stew"), friend_recipe], "totalCount": 2}
    )
    mock.get(f"{V2}/users/getMe").respond(json={"id": ME_ID, "name": "Me"})
    async with Client(server) as client:
        result = (
            await client.call_tool("search_recipes", {"query": "stew", "include_friends": True})
        ).structured_content
    assert b'"includeAllFriends":true' in route.calls.last.request.content.replace(b" ", b"")
    owners = {r["id"]: r["owner"] for r in result["recipes"]}
    assert owners == {"m1": None, "f1": "Friend"}


async def test_upstream_auth_failure_is_a_tool_error(server, mock: respx.MockRouter) -> None:
    mock.post(f"{V2}/recipes/searchRecipes").respond(401)
    async with Client(server) as client:
        result = await client.call_tool("search_recipes", {"query": "x"})
    assert result.is_error
    text = result.content[0].text
    assert "sign in again" in text
    assert "static-token-xyz" not in text
