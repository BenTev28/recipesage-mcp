from __future__ import annotations

import json
import logging

import httpx
import pytest
import respx

from recipesage_mcp.api import RecipeSageAuthError, RecipeSageClient, RecipeSageError, RecipeSageUnavailable
from recipesage_mcp.stdio_auth import PasswordTokenProvider, StaticTokenProvider

from .conftest import API, ME_ID, make_recipe

V2 = f"{API}/compat/v2"


@pytest.fixture
def mock() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as router:
        yield router


async def test_search_sends_post_body_and_bearer(mock: respx.MockRouter) -> None:
    route = mock.post(f"{V2}/recipes/searchRecipes").respond(
        json={"recipes": [make_recipe("r1", "Soup")], "totalCount": 1}
    )
    async with RecipeSageClient(API, StaticTokenProvider("static-token-xyz")) as client:
        data = await client.search_recipes("soup", labels=["dinner"], label_intersection=True)
    assert data["totalCount"] == 1
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer static-token-xyz"
    assert json.loads(request.content) == {
        "searchTerm": "soup",
        "folder": "main",
        "labels": ["dinner"],
        "labelIntersection": True,
    }


async def test_get_me_is_get(mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/users/getMe").respond(json={"id": ME_ID, "name": "Me"})
    async with RecipeSageClient(API, StaticTokenProvider("static-token-xyz")) as client:
        assert (await client.get_me())["id"] == ME_ID


async def test_static_token_401_is_auth_error(mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/users/getMe").respond(401, json={"message": "Unauthorized"})
    async with RecipeSageClient(API, StaticTokenProvider("static-token-xyz")) as client:
        with pytest.raises(RecipeSageAuthError):
            await client.get_me()


async def test_password_provider_logs_in_lazily_and_relogs_once(mock: respx.MockRouter) -> None:
    tokens = iter(["first-session-token", "second-session-token"])
    login = mock.post(f"{V2}/users/login").mock(
        side_effect=lambda req: httpx.Response(200, json={"token": next(tokens), "userId": ME_ID, "email": "e"})
    )
    me = mock.get(f"{V2}/users/getMe").mock(
        side_effect=[
            httpx.Response(200, json={"id": ME_ID}),
            httpx.Response(401),
            httpx.Response(200, json={"id": ME_ID}),
        ]
    )
    client: RecipeSageClient
    provider = PasswordTokenProvider("e@example.com", "the-password", lambda e, p: client.login(e, p))
    client = RecipeSageClient(API, provider)
    async with client:
        await client.get_me()
        await client.get_me()  # 401 -> re-login -> retry
    assert login.call_count == 2
    assert [c.request.headers["Authorization"] for c in me.calls] == [
        "Bearer first-session-token",
        "Bearer first-session-token",
        "Bearer second-session-token",
    ]
    assert json.loads(login.calls[0].request.content) == {"email": "e@example.com", "password": "the-password"}


async def test_bad_login_is_generic(mock: respx.MockRouter) -> None:
    mock.post(f"{V2}/users/login").respond(401, json={"message": "Password incorrect for user@example.com"})
    async with RecipeSageClient(API, None) as client:
        with pytest.raises(RecipeSageAuthError, match=r"^Invalid email or password\.$"):
            await client.login("user@example.com", "wrong-password")


async def test_4xx_message_is_redacted(mock: respx.MockRouter) -> None:
    mock.post(f"{V2}/recipes/searchRecipes").respond(400, json={"message": "bad input token=leaky-value-123"})
    async with RecipeSageClient(API, StaticTokenProvider("static-token-xyz")) as client:
        with pytest.raises(RecipeSageError) as info:
            await client.search_recipes("x")
    assert "leaky-value-123" not in str(info.value)
    assert info.value.status == 400


async def test_5xx_and_network_errors(mock: respx.MockRouter) -> None:
    mock.get(f"{V2}/users/getMe").mock(side_effect=[httpx.Response(502), httpx.ConnectError("nope")])
    async with RecipeSageClient(API, StaticTokenProvider("static-token-xyz")) as client:
        with pytest.raises(RecipeSageUnavailable, match="internal error"):
            await client.get_me()
        with pytest.raises(RecipeSageUnavailable, match="Could not reach"):
            await client.get_me()


async def test_no_secrets_in_debug_logs(mock: respx.MockRouter, caplog: pytest.LogCaptureFixture) -> None:
    """Even at DEBUG with httpx logging on, the password and token never reach the captured log."""
    from recipesage_mcp.redact import RedactingFilter

    caplog.handler.addFilter(RedactingFilter())
    mock.post(f"{V2}/users/login").respond(json={"token": "issued-session-token-777", "userId": ME_ID, "email": "e"})
    mock.get(f"{V2}/users/getMe").respond(500, text="stack trace mentioning issued-session-token-777")
    client: RecipeSageClient
    provider = PasswordTokenProvider("e@example.com", "pw-never-logged-42", lambda e, p: client.login(e, p))
    client = RecipeSageClient(API, provider)
    with caplog.at_level(logging.DEBUG):
        async with client:
            with pytest.raises(RecipeSageUnavailable):
                await client.get_me()
    assert "pw-never-logged-42" not in caplog.text
    assert "issued-session-token-777" not in caplog.text
