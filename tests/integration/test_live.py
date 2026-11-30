"""The real server against a disposable RecipeSage, through the MCP protocol."""

from __future__ import annotations

from typing import Any

from mcp import Client
import pytest

from recipesage_mcp.__main__ import stdio_client
from recipesage_mcp.config import load_settings
from recipesage_mcp.server import build_server

from .conftest import API_URL, PASSWORD, World

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not API_URL, reason="RS_IT_API_URL not set (see scripts_integration.sh)"),
]


def server_for(world: World, email: str, **overrides: Any):
    settings = load_settings(
        recipesage_api_url=world.api_url,
        recipesage_web_url="https://recipes.example.com",
        recipesage_email=email,
        recipesage_password=PASSWORD,
        **overrides,
    )
    return build_server(settings, stdio_client)


async def call(server, name: str, args: dict[str, Any] | None = None) -> Any:
    async with Client(server) as client:
        result = await client.call_tool(name, args or {})
    assert not result.is_error, result.content[0].text
    return result.structured_content


@pytest.fixture
def alice(world: World):
    return server_for(world, world.alice.email)


async def test_whoami_logs_in_with_password(world: World, alice) -> None:
    me = await call(alice, "whoami")
    assert me["id"] == world.alice.user_id
    assert me["email"] == world.alice.email


async def test_wrong_password_is_a_clean_error(world: World) -> None:
    settings = load_settings(
        recipesage_api_url=world.api_url, recipesage_email=world.alice.email, recipesage_password="wrong-password-x"
    )
    async with Client(build_server(settings, stdio_client)) as client:
        result = await client.call_tool("whoami", {})
    assert result.is_error
    assert "Invalid email or password" in result.content[0].text
    assert "wrong-password-x" not in result.content[0].text


async def test_search_own_and_friends(world: World, alice) -> None:
    tag = world.recipes["tag"]
    own = await call(alice, "search_recipes", {"query": tag})
    assert {r["id"] for r in own["recipes"]} == {world.recipes["soup"], world.recipes["bread"]}
    with_friends = await call(alice, "search_recipes", {"query": tag, "include_friends": True})
    owners = {r["id"]: r["owner"] for r in with_friends["recipes"]}
    assert owners[world.recipes["chili"]] == "Bob"
    assert owners[world.recipes["soup"]] is None


async def test_search_label_filter(world: World, alice) -> None:
    tag = world.recipes["tag"]
    both = await call(alice, "search_recipes", {"query": tag, "labels": ["dinner", "side"]})
    assert [r["id"] for r in both["recipes"]] == [world.recipes["soup"]]
    either = await call(alice, "search_recipes", {"query": tag, "labels": ["dinner", "side"], "label_match": "any"})
    assert {r["id"] for r in either["recipes"]} == {world.recipes["soup"], world.recipes["bread"]}


async def test_paging(world: World, alice) -> None:
    first = await call(alice, "search_recipes", {"query": world.recipes["tag"], "limit": 1})
    assert first["returned"] == 1
    assert first["next_offset"] == 1
    second = await call(alice, "search_recipes", {"query": world.recipes["tag"], "limit": 1, "offset": 1})
    assert second["next_offset"] is None
    assert first["recipes"][0]["id"] != second["recipes"][0]["id"]


async def test_find_by_ingredients(world: World, alice) -> None:
    result = await call(alice, "find_recipes_by_ingredients", {"ingredients": ["garlic"], "include_friends": True})
    ids = {r["id"] for r in result["recipes"]}
    assert {world.recipes["soup"], world.recipes["bread"]} <= ids
    assert world.recipes["chili"] not in ids


async def test_get_recipe(world: World, alice) -> None:
    recipe = await call(alice, "get_recipe", {"recipe_id": world.recipes["soup"]})
    assert recipe["ingredients"].startswith("[Base]\n4 tomatoes")
    assert recipe["yield"] == "4 servings"
    assert recipe["notes"] == "Freezes well."
    assert recipe["labels"] == ["dinner", "side"]
    assert recipe["nutrition"] == {"calories": 180}
    assert recipe["link"] == f"https://recipes.example.com/#/recipe/{world.recipes['soup']}"
    friends = await call(alice, "get_recipe", {"recipe_id": world.recipes["chili"]})
    assert friends["owner"] == "Bob"


async def test_friends_only_recipes_are_not_searchable_by_strangers(world: World) -> None:
    """Bob shares with friends only, so a non-friend's search doesn't find his recipes.

    (RecipeSage itself lets anyone who has a recipe's id open it by link, so get_recipe by id isn't a privacy
    boundary; this server adds no access beyond what RecipeSage allows.)
    """
    from .conftest import Seeder

    seed = Seeder(world.api_url)
    stranger = seed.register("Stranger")
    seed.http.close()
    result = await call(
        server_for(world, stranger.email), "search_recipes", {"query": world.recipes["tag"], "include_friends": True}
    )
    assert result["recipes"] == []


async def test_list_labels(world: World, alice) -> None:
    labels = {label["title"]: label["recipe_count"] for label in (await call(alice, "list_labels"))["labels"]}
    assert labels == {"dinner": 1, "side": 2}


async def test_shopping_list(world: World, alice) -> None:
    lists = (await call(alice, "list_shopping_lists"))["shopping_lists"]
    assert [(sl["id"], sl["item_count"]) for sl in lists] == [(world.shopping_list_id, 3)]
    detail = await call(alice, "get_shopping_list", {"shopping_list_id": world.shopping_list_id})
    assert (detail["remaining"], detail["completed"], detail["omitted_completed"]) == (2, 1, True)
    by_title = {i["title"]: i for i in detail["items"]}
    assert set(by_title) == {"milk", "4 tomatoes"}
    assert by_title["4 tomatoes"]["recipe"].startswith("Tomato Soup")


async def test_meal_plan(world: World, alice) -> None:
    plans = (await call(alice, "list_meal_plans"))["meal_plans"]
    assert [p["id"] for p in plans] == [world.meal_plan_id]
    week = await call(
        alice, "get_meal_plan_items", {"meal_plan_id": world.meal_plan_id, "start_date": world.week_start.isoformat()}
    )
    assert [(i["date"], i["meal"], i["title"]) for i in week["items"]] == [
        ("2030-01-08", "breakfast", "Oatmeal"),
        ("2030-01-08", "dinner", "Soup night"),
    ]
    assert week["items"][1]["recipe"]["id"] == world.recipes["soup"]


async def test_other_users_data_is_not_visible(world: World) -> None:
    bob = server_for(world, world.bob.email)
    assert (await call(bob, "list_shopping_lists"))["shopping_lists"] == []
    assert (await call(bob, "list_meal_plans"))["meal_plans"] == []
