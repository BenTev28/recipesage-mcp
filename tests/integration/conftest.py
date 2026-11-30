"""Integration fixtures: seed a disposable RecipeSage stack (tests/integration/compose.yaml).

Runs only when RS_IT_API_URL is set (scripts_integration.sh and CI do this). Never point it at a real
instance: it registers accounts and creates data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import os
import struct
from typing import Any
import uuid
import zlib

import httpx
import pytest

API_URL = os.environ.get("RS_IT_API_URL")
PASSWORD = "integration-test-password"  # disposable stack only


@dataclass
class Account:
    email: str
    user_id: str
    token: str


@dataclass
class World:
    api_url: str
    alice: Account
    bob: Account
    recipes: dict[str, str] = field(default_factory=dict)
    shopping_list_id: str = ""
    meal_plan_id: str = ""
    week_start: date = field(default_factory=date.today)


class Seeder:
    def __init__(self, api_url: str) -> None:
        self.http = httpx.Client(base_url=api_url.rstrip("/") + "/compat/v2/", timeout=30)

    def call(self, path: str, token: str | None = None, body: Any = None) -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = self.http.post(path, json=body, headers=headers)
        if response.is_error:
            message = response.json().get("message") if "json" in response.headers.get("content-type", "") else ""
            raise AssertionError(f"seeding {path} failed: HTTP {response.status_code} {message}")
        return response.json()

    def get(self, path: str, token: str, **params: str) -> Any:
        response = self.http.get(path, params=params, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        return response.json()

    def upload_image(self, token: str) -> str:
        """Upload a 1x1 PNG the way the web app does (RecipeSage won't fetch images from private addresses)."""
        base = str(self.http.base_url).removesuffix("compat/v2/")
        response = self.http.post(
            f"{base}images/createRecipeImage",
            files={"file": ("tiny.png", tiny_png(), "image/png")},
            headers={"Authorization": f"Bearer {token}"},
        )
        response.raise_for_status()
        return str(response.json()["id"])

    def register(self, name: str) -> Account:
        email = f"{name.lower()}-{uuid.uuid4().hex[:10]}@example.com"
        data = self.call("users/register", body={"name": name, "email": email, "password": PASSWORD})
        return Account(email=email, user_id=data["userId"], token=data["token"])

    def recipe(self, token: str, title: str, ingredients: str, **extra: Any) -> str:
        body = {
            "title": title,
            "description": "",
            "yield": "",
            "activeTime": "",
            "totalTime": "",
            "source": "",
            "url": "",
            "notes": "",
            "ingredients": ingredients,
            "instructions": "Cook it.",
            "rating": None,
            "folder": "main",
            "labelIds": [],
            "imageIds": [],
            **extra,
        }
        return str(self.call("recipes/createRecipe", token, body)["id"])


def tiny_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


@pytest.fixture(scope="session")
def seeder() -> Any:
    assert API_URL is not None
    seed = Seeder(API_URL)
    yield seed
    seed.http.close()


@pytest.fixture(scope="session")
def world() -> World:
    assert API_URL is not None
    seed = Seeder(API_URL)
    alice, bob = seed.register("Alice"), seed.register("Bob")
    w = World(api_url=API_URL, alice=alice, bob=bob)
    # A token unique to this run, so searches only match this run's data.
    tag = uuid.uuid4().hex[:8]
    w.recipes["soup"] = seed.recipe(
        alice.token,
        f"Tomato Soup {tag}",
        "[Base]\n4 tomatoes\n1 onion\n2 cloves garlic",
        **{"yield": "4 servings"},
        notes="Freezes well.",
        nutritionCalories=180,
    )
    w.recipes["bread"] = seed.recipe(alice.token, f"Garlic Bread {tag}", "1 baguette\n3 cloves garlic\nbutter")
    w.recipes["chili"] = seed.recipe(bob.token, f"Bean Chili {tag}", "2 cans beans\n1 onion\nchili powder")
    w.recipes["tag"] = tag  # type: ignore[assignment]
    seed.call("labels/upsertLabel", alice.token, {"title": "dinner", "addToRecipeIds": [w.recipes["soup"]]})
    seed.call(
        "labels/upsertLabel", alice.token, {"title": "side", "addToRecipeIds": [w.recipes["bread"], w.recipes["soup"]]}
    )
    # Friendship both ways, and Bob shares all his recipes with friends through his profile.
    seed.call("users/createFriendship", alice.token, {"friendId": bob.user_id})
    seed.call("users/createFriendship", bob.token, {"friendId": alice.user_id})
    seed.call(
        "users/updateMyProfile",
        bob.token,
        {
            "handle": f"bob{tag}",
            "enableProfile": True,
            "profileItems": [{"title": "All my recipes", "type": "all-recipes", "visibility": "friends-only"}],
        },
    )
    sl = seed.call("shoppingLists/createShoppingList", alice.token, {"title": "Groceries", "collaboratorUserIds": []})
    w.shopping_list_id = sl["id"]
    seed.call(
        "shoppingLists/createShoppingListItems",
        alice.token,
        {
            "shoppingListId": sl["id"],
            "items": [
                {"title": "milk", "recipeId": None},
                {"title": "4 tomatoes", "recipeId": w.recipes["soup"]},
                {"title": "eggs", "recipeId": None, "completed": True},
            ],
        },
    )
    mp = seed.call("mealPlans/createMealPlan", alice.token, {"title": "This week", "collaboratorUserIds": []})
    w.meal_plan_id = mp["id"]
    w.week_start = date(2030, 1, 7)
    seed.call(
        "mealPlans/createMealPlanItems",
        alice.token,
        {
            "mealPlanId": mp["id"],
            "items": [
                {"title": "Soup night", "scheduledDate": "2030-01-08", "meal": "dinner", "recipeId": w.recipes["soup"]},
                {"title": "Oatmeal", "scheduledDate": "2030-01-08", "meal": "breakfast", "recipeId": None},
                {"title": "Out of range", "scheduledDate": str(date(2030, 1, 7) + timedelta(days=30)),
                 "meal": "lunch", "recipeId": None},
            ],
        },
    )  # fmt: skip
    seed.http.close()
    return w
