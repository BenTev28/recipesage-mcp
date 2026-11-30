"""Write tools against a disposable RecipeSage: updates keep everything they don't change.

Each test makes its own data, so the read tests' fixtures stay as they were.
"""

from __future__ import annotations

from typing import Any

from mcp import Client
import pytest

from recipesage_mcp.recipe_edit import current_fields

from .conftest import API_URL, Seeder, World
from .test_live import call, server_for

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not API_URL, reason="RS_IT_API_URL not set (see scripts_integration.sh)"),
]


@pytest.fixture
def alice(world: World):
    return server_for(world, world.alice.email, enable_delete_tools=True)


async def call_error(server, name: str, args: dict[str, Any]) -> str:
    async with Client(server) as client:
        result = await client.call_tool(name, args)
    assert result.is_error
    return str(result.content[0].text)


def rich_recipe(seeder: Seeder, world: World, title: str) -> str:
    """A recipe with everything a careless update could lose: images, labels, links, nutrition, dates."""
    token = world.alice.token
    # One image: RecipeSage keeps only the first image for accounts without its multi-image feature.
    # Image order across several images is covered by the unit tests.
    images = [seeder.upload_image(token)]
    recipe_id = seeder.recipe(
        token,
        title,
        "[Base]\n2 tomatoes",
        **{"yield": "2 bowls"},
        description="Rich.",
        notes="Original notes.",
        source="Test kitchen",
        url="https://example.com/rich",
        rating=4,
        lastMadeAt="2026-03-04",
        imageIds=images,
        linkedRecipeIds=[world.recipes["bread"]],
        nutritionCalories=180,
        nutritionProtein=0,
        nutritionServingSize="1 bowl",
        nutritionOtherDetails="per bowl",
    )
    seeder.call("labels/upsertLabel", token, {"title": "keep-me", "addToRecipeIds": [recipe_id]})
    seeder.call("labels/upsertLabel", token, {"title": "drop-me", "addToRecipeIds": [recipe_id]})
    return recipe_id


def get_raw(seeder: Seeder, world: World, recipe_id: str) -> dict[str, Any]:
    raw: dict[str, Any] = seeder.get("recipes/getRecipe", world.alice.token, id=recipe_id)
    return raw


async def test_update_changes_one_field_and_keeps_the_rest(world: World, seeder: Seeder, alice) -> None:
    recipe_id = rich_recipe(seeder, world, "Rich soup")
    before = get_raw(seeder, world, recipe_id)
    assert len(before["recipeImages"]) == 1
    assert len(before["recipeLabels"]) == 2

    result = await call(alice, "update_recipe", {"recipe_id": recipe_id, "notes": "New notes."})
    assert result["changed"] == ["notes"]

    after = get_raw(seeder, world, recipe_id)
    assert after["notes"] == "New notes."
    expected = current_fields(before) | {"notes": "New notes."}
    assert current_fields(after) == expected
    assert [i["imageId"] for i in after["recipeImages"]] == [i["imageId"] for i in before["recipeImages"]]


async def test_label_tools_keep_other_labels_and_images(world: World, seeder: Seeder, alice) -> None:
    recipe_id = rich_recipe(seeder, world, "Labelled soup")
    before = current_fields(get_raw(seeder, world, recipe_id))

    added = await call(alice, "add_labels_to_recipe", {"recipe_id": recipe_id, "labels": ["Keep-Me", "winter"]})
    assert added["recipe"]["labels"] == ["drop-me", "keep-me", "winter"]
    removed = await call(alice, "remove_labels_from_recipe", {"recipe_id": recipe_id, "labels": ["drop-me"]})
    assert removed["recipe"]["labels"] == ["keep-me", "winter"]

    after = current_fields(get_raw(seeder, world, recipe_id))
    assert {k: v for k, v in after.items() if k != "labelIds"} == {k: v for k, v in before.items() if k != "labelIds"}
    assert len(after["labelIds"]) == 2


async def test_create_recipe_with_new_label(world: World, alice) -> None:
    result = await call(
        alice,
        "create_recipe",
        {"title": "Quick toast", "ingredients": "bread\nbutter", "labels": ["breakfast-it"], "total_time": "5 minutes"},
    )
    recipe = result["recipe"]
    assert result["action"] == "created"
    assert recipe["labels"] == ["breakfast-it"]
    assert recipe["total_time"] == "5 minutes"
    assert recipe["rating"] is None
    assert recipe["owner"] is None


async def test_friends_recipe_is_read_only(world: World, seeder: Seeder, alice) -> None:
    text = await call_error(alice, "update_recipe", {"recipe_id": world.recipes["chili"], "title": "Taken"})
    assert "belongs to Bob" in text
    chili = seeder.get("recipes/getRecipe", world.bob.token, id=world.recipes["chili"])
    assert chili["title"].startswith("Bean Chili")


async def test_delete_recipe(world: World, seeder: Seeder, alice) -> None:
    recipe_id = seeder.recipe(world.alice.token, "Short-lived", "nothing")
    assert "confirm=true" in await call_error(alice, "delete_recipe", {"recipe_id": recipe_id})
    result = await call(alice, "delete_recipe", {"recipe_id": recipe_id, "confirm": True})
    assert result["title"] == "Short-lived"
    assert "No recipe" in await call_error(alice, "get_recipe", {"recipe_id": recipe_id})


async def test_import_from_unreachable_url_saves_nothing(world: World, alice) -> None:
    text = await call_error(alice, "import_recipe_from_url", {"url": "http://127.0.0.1:9/recipe"})
    assert "RecipeSage" in text


async def test_shopping_list_round_trip(world: World, seeder: Seeder, alice) -> None:
    sl = seeder.call(
        "shoppingLists/createShoppingList", world.alice.token, {"title": "Trip", "collaboratorUserIds": []}
    )
    list_id = sl["id"]
    added = await call(alice, "add_shopping_list_items", {"shopping_list_id": list_id, "items": ["milk", "bread"]})
    assert added["shopping_list"]["remaining"] == 2

    from_recipe = await call(
        alice,
        "add_recipe_to_shopping_list",
        {"shopping_list_id": list_id, "recipe_id": world.recipes["soup"], "skip": ["garlic"]},
    )
    items = {item["title"]: item for item in from_recipe["shopping_list"]["items"]}
    assert set(items) == {"milk", "bread", "4 tomatoes", "1 onion"}  # [Base] heading and garlic skipped
    assert items["1 onion"]["recipe"].startswith("Tomato Soup")

    checked = await call(
        alice,
        "check_off_shopping_list_items",
        {"shopping_list_id": list_id, "item_ids": [items["milk"]["id"], items["bread"]["id"]]},
    )
    assert checked["shopping_list"]["remaining"] == 2
    assert checked["shopping_list"]["completed"] == 2

    removed = await call(
        alice,
        "remove_shopping_list_items",
        {"shopping_list_id": list_id, "item_ids": [items["4 tomatoes"]["id"]], "confirm": True},
    )
    assert [item["title"] for item in removed["shopping_list"]["items"]] == ["1 onion"]


async def test_meal_plan_round_trip(world: World, seeder: Seeder, alice) -> None:
    mp = seeder.call("mealPlans/createMealPlan", world.alice.token, {"title": "Next", "collaboratorUserIds": []})
    result = await call(
        alice,
        "add_meal_plan_items",
        {
            "meal_plan_id": mp["id"],
            "items": [
                {"date": "2030-02-01", "meal": "dinner", "recipe_id": world.recipes["soup"]},
                {"date": "2030-02-02", "meal": "lunch", "title": "Leftovers", "notes": "soup again"},
            ],
        },
    )
    items = result["meal_plan"]["items"]
    assert [(i["date"][:10], i["meal"], i["title"]) for i in items] == [
        ("2030-02-01", "dinner", items[0]["recipe"]["title"]),
        ("2030-02-02", "lunch", "Leftovers"),
    ]
    assert items[1]["notes"] == "soup again"

    await call(
        alice, "remove_meal_plan_items", {"meal_plan_id": mp["id"], "item_ids": [items[1]["id"]], "confirm": True}
    )
    left = await call(alice, "get_meal_plan_items", {"meal_plan_id": mp["id"], "start_date": "2030-02-01"})
    assert [i["title"] for i in left["items"]] == [items[0]["title"]]
