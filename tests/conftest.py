from __future__ import annotations

from collections.abc import Iterator
import os

import pytest

from recipesage_mcp.config import Settings, load_settings

API = "https://recipes.example.com/api"
WEB = "https://recipes.example.com"
ME_ID = "11111111-1111-4111-8111-111111111111"
FRIEND_ID = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: os.PathLike[str]) -> Iterator[None]:
    """Isolate tests from the developer's environment and any local .env file."""
    for key in list(os.environ):
        if key.startswith(("RECIPESAGE_", "MCP_")) or key in {
            "TOKEN_ENCRYPTION_KEY",
            "DATA_DIR",
            "ALLOWED_EMAILS",
            "ALLOWED_USER_IDS",
            "ALLOWED_REDIRECT_HOSTS",
            "FORWARDED_ALLOW_IPS",
            "ENABLE_WRITE_TOOLS",
            "ENABLE_DELETE_TOOLS",
            "LOG_LEVEL",
            "HTTP_TIMEOUT_SECONDS",
        }:
            monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    yield


@pytest.fixture
def settings() -> Settings:
    return load_settings(
        recipesage_api_url=API,
        recipesage_web_url=WEB,
        recipesage_session_token="test-session-token-abcdef",
    )


def make_recipe(recipe_id: str, title: str, *, user_id: str = ME_ID, **extra: object) -> dict[str, object]:
    recipe: dict[str, object] = {
        "id": recipe_id,
        "userId": user_id,
        "fromUserId": None,
        "title": title,
        "description": "",
        "yield": "",
        "activeTime": "",
        "totalTime": "",
        "source": "",
        "url": "",
        "folder": "main",
        "createdAt": "2026-01-01T00:00:00.000Z",
        "updatedAt": "2026-01-01T00:00:00.000Z",
        "lastMadeAt": None,
        "rating": None,
        "recipeLabels": [],
        "recipeImages": [],
        "fromUser": None,
        "user": {"id": user_id, "name": "Owner", "handle": None, "enableProfile": False, "profileImages": []},
    }
    recipe.update(extra)
    return recipe
