"""http mode against a disposable RecipeSage: real sign-in, tool calls as each user, refresh and revocation."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from recipesage_mcp.config import load_settings
from recipesage_mcp.http_app import build_http_app

from ..oauth_flow import PUBLIC, OAuthFlow
from .conftest import API_URL, PASSWORD, World

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not API_URL, reason="RS_IT_API_URL not set (see scripts_integration.sh)"),
]


@asynccontextmanager
async def running(world: World, tmp_path: Any, **overrides: Any) -> AsyncIterator[OAuthFlow]:
    settings = load_settings(
        recipesage_api_url=world.api_url,
        recipesage_web_url="https://recipes.example.com",
        mcp_transport="http",
        mcp_public_url=PUBLIC,
        token_encryption_key="integration-test-key-" + "x" * 32,
        data_dir=str(tmp_path / "data"),
        **overrides,
    )
    app = build_http_app(settings)
    async with app.router.lifespan_context(app):
        flow = OAuthFlow(app)
        try:
            yield flow
        finally:
            await flow.http.aclose()


async def session_valid(world: World, token: str) -> bool:
    async with httpx.AsyncClient(base_url=world.api_url.rstrip("/") + "/compat/v2/") as http:
        response = await http.get("users/validateSession", headers={"Authorization": f"Bearer {token}"})
    return response.status_code == 200


async def test_each_user_acts_as_themselves(world: World, tmp_path: Any) -> None:
    async with running(world, tmp_path) as alice_flow:
        alice_tokens = await alice_flow.tokens(world.alice.email, PASSWORD)
        bob_flow = OAuthFlow(alice_flow.app)
        bob_tokens = await bob_flow.tokens(world.bob.email, PASSWORD)
        try:
            async with alice_flow.mcp(alice_tokens.access) as client:
                me = (await client.call_tool("whoami", {})).structured_content
                found = await client.call_tool(
                    "search_recipes", {"query": world.recipes["tag"], "include_friends": True}
                )
            assert me is not None
            assert me["id"] == world.alice.user_id
            assert found.structured_content is not None
            owners = {r["id"]: r["owner"] for r in found.structured_content["recipes"]}
            assert owners[world.recipes["chili"]] == "Bob"  # shared by a friend
            assert owners[world.recipes["soup"]] is None  # her own

            async with bob_flow.mcp(bob_tokens.access) as client:
                me = (await client.call_tool("whoami", {})).structured_content
                lists = (await client.call_tool("list_shopping_lists", {})).structured_content
            assert me is not None
            assert me["id"] == world.bob.user_id
            assert lists is not None
            assert lists["shopping_lists"] == []  # Alice's list isn't visible to Bob
        finally:
            await bob_flow.http.aclose()


async def test_wrong_password_is_refused(world: World, tmp_path: Any) -> None:
    async with running(world, tmp_path) as flow:
        assert (await flow.register()).status_code == 201
        txn = await flow.open_login()
        response = await flow.submit(txn, world.alice.email, "not-the-password")
        assert response.status_code == 401
        assert "Invalid email or password." in response.text


async def test_refresh_then_revoke_ends_the_recipesage_session(world: World, tmp_path: Any) -> None:
    async with running(world, tmp_path) as flow:
        tokens = await flow.tokens(world.alice.email, PASSWORD)
        refreshed = await flow.refresh(tokens.refresh)
        assert refreshed.status_code == 200, refreshed.text
        access = refreshed.json()["access_token"]

        oauth = flow.oauth
        grant = await oauth.load_access_token(access)
        assert grant is not None
        upstream = await oauth.upstream_token(grant.grant_id)
        assert upstream is not None
        assert await session_valid(world, upstream)

        response = await flow.http.post("/revoke", data={"token": access, **flow.client_auth()})
        assert response.status_code == 200
        assert not await session_valid(world, upstream)
        response = await flow.http.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": f"Bearer {access}"}
        )
        assert response.status_code == 401
