"""http mode end to end: OAuth metadata, registration, sign-in page, tokens, tool calls, refresh and revocation.

The ASGI app runs in-process. RecipeSage is mocked with respx (which patches `httpx`); the MCP client uses
`httpx2` over an ASGI transport, so it reaches the app directly and isn't affected by the mock.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import httpx2
from mcp import Client
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken
import pytest
import respx
from starlette.applications import Starlette

from recipesage_mcp.config import Settings, load_settings
from recipesage_mcp.http_app import DB_FILENAME, build_http_app
from recipesage_mcp.oauth.provider import CODE_TTL, REFRESH_TTL

from .conftest import API, ME_ID, WEB
from .oauth_flow import PUBLIC, OAuthFlow, Tokens

V2 = f"{API}/compat/v2"
EMAIL = "cook@example.com"
PASSWORD = "correct-horse-battery-staple"
UPSTREAM = "upstream-session-token-0123456789"


class Clock:
    def __init__(self) -> None:
        self.now = 1_900_000_000.0

    def __call__(self) -> float:
        return self.now


def http_settings(tmp_path: Any, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "recipesage_api_url": API,
        "recipesage_web_url": WEB,
        "mcp_transport": "http",
        "mcp_public_url": PUBLIC,
        "token_encryption_key": "k" * 43,
        "data_dir": str(tmp_path / "data"),
    }
    values.update(overrides)
    return load_settings(**values)


class Harness(OAuthFlow):
    """The flow against mocked RecipeSage: signs in as EMAIL / PASSWORD unless told otherwise."""

    def __init__(self, app: Starlette, mock: respx.MockRouter) -> None:
        super().__init__(app)
        self.mock = mock

    def mock_login(self, user_id: str = ME_ID, email: str = EMAIL) -> respx.Route:
        return self.mock.post(f"{V2}/users/login").respond(json={"token": UPSTREAM, "userId": user_id, "email": email})

    async def submit(self, txn: str, email: str = EMAIL, password: str = PASSWORD, **extra: str) -> httpx.Response:
        return await super().submit(txn, email, password, **extra)

    async def sign_in(self, email: str = EMAIL, password: str = PASSWORD) -> str:
        self.mock_login()
        return await super().sign_in(email, password)

    async def tokens(self, email: str = EMAIL, password: str = PASSWORD) -> Tokens:
        return await super().tokens(email, password)


@pytest.fixture
def mock() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{V2}/users/logout", name="logout").respond(json={})
        router.get(f"{V2}/users/validateSession", name="validate").respond(json={})
        yield router


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def start(tmp_path: Any, mock: respx.MockRouter, clock: Clock) -> Any:
    """`async with start(**settings) as harness:` runs the app (and its lifespan) for the block."""

    @asynccontextmanager
    async def run(**overrides: Any) -> AsyncIterator[Harness]:
        app = build_http_app(http_settings(tmp_path, **overrides), clock=clock)
        async with app.router.lifespan_context(app):
            harness = Harness(app, mock)
            try:
                yield harness
            finally:
                await harness.http.aclose()

    return run


class MemoryStorage:
    def __init__(self) -> None:
        self.tokens: OAuthToken | None = None
        self.client: OAuthClientInformationFull | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client = client_info


# metadata and discovery


async def test_sdk_oauth_client_discovers_registers_and_signs_in(start: Any) -> None:
    """Interop: the SDK's own OAuth client finds everything from a bare 401, as a connector would."""
    async with start() as harness:
        harness.mock_login()
        harness.mock.get(f"{V2}/users/getMe").respond(json={"id": ME_ID, "name": "Cook", "email": EMAIL})
        result: dict[str, AuthorizationCodeResult] = {}

        async def browser(authorize_url: str) -> None:
            redirect = await harness.http.get(authorize_url)
            assert redirect.status_code == 302
            page = await harness.http.get(redirect.headers["location"])
            assert page.status_code == 200
            txn = parse_qs(urlparse(str(page.url)).query)["txn"][0]
            done = await harness.submit(txn)
            query = parse_qs(urlparse(done.headers["location"]).query)
            assert query["iss"] == [PUBLIC]
            result["code"] = AuthorizationCodeResult(
                code=query["code"][0], state=query["state"][0], iss=query["iss"][0]
            )

        async def callback() -> AuthorizationCodeResult:
            return result["code"]

        auth = OAuthClientProvider(
            server_url=f"{PUBLIC}/mcp",
            client_metadata=OAuthClientMetadata(
                client_name="SDK client", redirect_uris=["http://localhost:3030/callback"]
            ),
            storage=MemoryStorage(),
            redirect_handler=browser,
            callback_handler=callback,
        )
        http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=harness.app), auth=auth, timeout=10)
        async with Client(streamable_http_client(f"{PUBLIC}/mcp", http_client=http)) as client:
            whoami = await client.call_tool("whoami", {})
        assert not whoami.is_error, whoami.content
        assert whoami.structured_content is not None
        assert whoami.structured_content["id"] == ME_ID


async def test_metadata_and_unauthenticated_challenge(start: Any) -> None:
    async with start() as harness:
        prm = (await harness.http.get("/.well-known/oauth-protected-resource/mcp")).json()
        assert prm["resource"] == f"{PUBLIC}/mcp"
        assert prm["authorization_servers"] == [PUBLIC]

        meta = (await harness.http.get("/.well-known/oauth-authorization-server")).json()
        assert meta["issuer"] == PUBLIC
        assert meta["authorization_endpoint"] == f"{PUBLIC}/authorize"
        assert meta["token_endpoint"] == f"{PUBLIC}/token"
        assert meta["registration_endpoint"] == f"{PUBLIC}/register"
        assert meta["revocation_endpoint"] == f"{PUBLIC}/revoke"
        assert meta["code_challenge_methods_supported"] == ["S256"]

        response = await harness.http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert response.status_code == 401
        assert "/.well-known/oauth-protected-resource/mcp" in response.headers["www-authenticate"]

        assert (await harness.http.get("/healthz")).text == "ok"


async def test_unknown_bearer_token_is_rejected(start: Any) -> None:
    async with start() as harness:
        response = await harness.http.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": "Bearer rsm_at_nope"}
        )
        assert response.status_code == 401


# the happy path


async def test_sign_in_and_call_tools_as_that_user(start: Any) -> None:
    async with start() as harness:
        tokens = await harness.tokens()
        get_me = harness.mock.get(f"{V2}/users/getMe").respond(
            json={"id": ME_ID, "name": "Cook", "handle": None, "email": EMAIL}
        )
        async with harness.mcp(tokens.access) as client:
            result = await client.call_tool("whoami", {})
        assert not result.is_error, result.content
        assert result.structured_content is not None
        assert result.structured_content["id"] == ME_ID
        assert get_me.calls.last.request.headers["authorization"] == f"Bearer {UPSTREAM}"


async def test_confidential_client_with_secret(start: Any) -> None:
    async with start() as harness:
        response = await harness.register(token_endpoint_auth_method="client_secret_post")
        assert response.status_code == 201
        assert harness.client_secret
        await harness.tokens()


async def test_login_page_names_instance_client_and_redirect(start: Any) -> None:
    async with start() as harness:
        assert (await harness.register(client_name="<script>Evil</script>")).status_code == 201
        response = await harness.authorize()
        page = await harness.http.get(response.headers["location"])
        assert "recipes.example.com" in page.text
        assert "claude.ai" in page.text
        assert "&lt;script&gt;Evil&lt;/script&gt;" in page.text
        assert "<script>" not in page.text
        assert page.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert page.headers["cache-control"] == "no-store"
        cookie = page.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "samesite=lax" in cookie
        assert "path=/login" in cookie


# sign-in failures


async def test_wrong_password_is_generic_and_rate_limited(start: Any) -> None:
    async with start() as harness:
        assert (await harness.register()).status_code == 201
        login = harness.mock.post(f"{V2}/users/login").respond(401, json={"message": "Incorrect password"})
        txn = await harness.open_login()
        for _ in range(5):
            response = await harness.submit(txn, password="wrong-password")
            assert response.status_code == 401
            assert "Invalid email or password." in response.text
            assert "Incorrect password" not in response.text
        assert login.call_count == 5
        response = await harness.submit(txn, password="wrong-password")
        assert response.status_code == 429
        assert login.call_count == 5  # blocked before reaching RecipeSage


async def test_upstream_unreachable(start: Any) -> None:
    async with start() as harness:
        assert (await harness.register()).status_code == 201
        harness.mock.post(f"{V2}/users/login").mock(side_effect=httpx.ConnectError("boom"))
        txn = await harness.open_login()
        response = await harness.submit(txn)
        assert response.status_code == 503
        assert "reach RecipeSage" in response.text


async def test_sign_in_must_happen_in_the_browser_that_opened_it(start: Any) -> None:
    async with start() as harness:
        assert (await harness.register()).status_code == 201
        login = harness.mock_login()
        response = await harness.authorize()
        location = response.headers["location"]
        txn = parse_qs(urlparse(location).query)["txn"][0]

        # A POST from a browser that never opened the page (e.g. a cross-site form) is refused.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=harness.app), base_url=PUBLIC) as other:
            refused = await other.post("/login", data={"txn": txn, "email": EMAIL, "password": PASSWORD})
            assert refused.status_code == 400
            # Once the user's browser has opened it, a second browser can't use the link either.
            assert (await harness.http.get(location)).status_code == 200
            assert (await other.get(location)).status_code == 400
            refused = await other.post("/login", data={"txn": txn, "email": EMAIL, "password": PASSWORD})
            assert refused.status_code == 400
        assert login.call_count == 0
        assert (await harness.submit(txn)).status_code == 302


async def test_sign_in_link_is_single_use_and_expires(start: Any, clock: Clock) -> None:
    async with start() as harness:
        assert (await harness.register()).status_code == 201
        harness.mock_login()
        txn = await harness.open_login()
        assert (await harness.submit(txn)).status_code == 302
        assert (await harness.submit(txn)).status_code == 400

        txn = await harness.open_login()
        clock.now += 11 * 60
        response = await harness.submit(txn)
        assert response.status_code == 400
        assert "expired" in response.text


async def test_cancel_returns_access_denied(start: Any) -> None:
    async with start() as harness:
        assert (await harness.register()).status_code == 201
        txn = await harness.open_login()
        response = await harness.http.post("/login", data={"txn": txn, "action": "cancel"})
        assert response.status_code == 302
        query = parse_qs(urlparse(response.headers["location"]).query)
        assert query["error"] == ["access_denied"]
        assert query["state"] == ["state-123"]


async def test_allow_list_refuses_other_accounts_and_signs_them_out(start: Any, mock: respx.MockRouter) -> None:
    async with start(allowed_emails="someone-else@example.com") as harness:
        assert (await harness.register()).status_code == 201
        harness.mock_login()
        logout = mock.routes["logout"]
        txn = await harness.open_login()
        response = await harness.submit(txn)
        assert response.status_code == 403
        assert logout.calls.last.request.headers["authorization"] == f"Bearer {UPSTREAM}"


async def test_allow_list_accepts_listed_account(start: Any) -> None:
    async with start(allowed_emails=EMAIL.upper(), allowed_user_ids="") as harness:
        await harness.tokens()


# registration and authorization policy


async def test_registration_rejects_unsafe_or_disallowed_redirects(start: Any) -> None:
    async with start(allowed_redirect_hosts="claude.ai,localhost") as harness:
        assert (await harness.register(redirect_uris=["http://attacker.example.com/cb"])).status_code == 400
        assert (await harness.register(redirect_uris=["https://attacker.example.com/cb"])).status_code == 400
        assert (await harness.register(redirect_uris=["http://localhost:33418/callback"])).status_code == 201
        assert (await harness.register()).status_code == 201


async def test_resource_for_another_server_is_refused(start: Any) -> None:
    async with start() as harness:
        assert (await harness.register()).status_code == 201
        response = await harness.authorize(resource="https://elsewhere.example.com/mcp")
        assert response.status_code == 302
        query = parse_qs(urlparse(response.headers["location"]).query)
        assert query["error"] == ["invalid_target"]


async def test_code_is_single_use_and_needs_the_verifier(start: Any) -> None:
    async with start() as harness:
        code = await harness.sign_in()
        good_verifier = harness.verifier
        harness.verifier = "x" * 50
        assert (await harness.exchange(code)).status_code == 400
        harness.verifier = good_verifier
        assert (await harness.exchange(code)).status_code == 200
        second = await harness.exchange(code)
        assert second.status_code == 400
        assert second.json()["error"] == "invalid_grant"


async def test_code_expires(start: Any, clock: Clock) -> None:
    async with start() as harness:
        code = await harness.sign_in()
        clock.now += CODE_TTL + 1
        assert (await harness.exchange(code)).status_code == 400


# refresh, expiry and revocation


async def test_refresh_rotates_tokens(start: Any) -> None:
    async with start() as harness:
        tokens = await harness.tokens()
        response = await harness.refresh(tokens.refresh)
        assert response.status_code == 200, response.text
        new = response.json()
        assert new["access_token"] != tokens.access
        assert new["refresh_token"] != tokens.refresh
        assert (await harness.refresh(tokens.refresh)).status_code == 400  # old refresh token is spent
        assert await harness.oauth.load_access_token(tokens.access) is None  # old access token is gone
        assert await harness.oauth.load_access_token(new["access_token"]) is not None


async def test_refresh_fails_once_the_recipesage_session_expired(start: Any, mock: respx.MockRouter) -> None:
    async with start() as harness:
        tokens = await harness.tokens()
        mock.get(f"{V2}/users/validateSession").respond(401, json={"message": "expired"})
        response = await harness.refresh(tokens.refresh)
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"
        assert await harness.oauth.load_access_token(tokens.access) is None


async def test_rejected_upstream_session_ends_the_connection(start: Any) -> None:
    async with start() as harness:
        tokens = await harness.tokens()
        harness.mock.get(f"{V2}/users/getMe").respond(401, json={"message": "Session expired"})
        async with harness.mcp(tokens.access) as client:
            result = await client.call_tool("whoami", {})
        assert result.is_error
        assert "sign in again" in str(result.content)
        assert await harness.oauth.load_access_token(tokens.access) is None
        assert (await harness.refresh(tokens.refresh)).status_code == 400


async def test_revoke_signs_out_of_recipesage(start: Any, mock: respx.MockRouter) -> None:
    async with start() as harness:
        tokens = await harness.tokens()
        logout = mock.routes["logout"]
        response = await harness.http.post("/revoke", data={"token": tokens.refresh, **harness.client_auth()})
        assert response.status_code == 200
        assert logout.call_count == 1
        assert logout.calls.last.request.headers["authorization"] == f"Bearer {UPSTREAM}"
        assert await harness.oauth.load_access_token(tokens.access) is None


async def test_access_token_expires(start: Any, clock: Clock) -> None:
    async with start() as harness:
        tokens = await harness.tokens()
        clock.now += 3601
        assert await harness.oauth.load_access_token(tokens.access) is None
        assert (await harness.refresh(tokens.refresh)).status_code == 200


async def test_maintenance_signs_out_abandoned_sign_ins_and_expired_grants(
    start: Any, mock: respx.MockRouter, clock: Clock
) -> None:
    async with start() as harness:
        logout = mock.routes["logout"]
        await harness.sign_in()  # code never exchanged
        await harness.tokens()  # grant whose refresh token will expire
        clock.now += REFRESH_TTL + 1
        await harness.oauth.maintenance_once()
        assert logout.call_count == 2


# secrecy


async def test_store_holds_no_plaintext_secrets(start: Any, tmp_path: Any) -> None:
    async with start() as harness:
        tokens = await harness.tokens()
        raw = b""
        for path in (tmp_path / "data").iterdir():
            assert path.name.startswith(DB_FILENAME)
            raw += path.read_bytes()
            assert path.stat().st_mode & 0o077 == 0, f"{path.name} is readable by others"
        for secret in (UPSTREAM, PASSWORD, tokens.access, tokens.refresh):
            assert secret.encode() not in raw


async def test_flow_logs_no_secrets(start: Any, caplog: pytest.LogCaptureFixture) -> None:
    async with start() as harness:
        caplog.set_level(logging.DEBUG)
        tokens = await harness.tokens()
        await harness.refresh(tokens.refresh)
        await harness.http.post("/revoke", data={"token": tokens.access, **harness.client_auth()})
        info_and_up = "\n".join(r.getMessage() for r in caplog.records if r.levelno >= logging.INFO)
        for secret in (UPSTREAM, PASSWORD, EMAIL, tokens.access, tokens.refresh):
            assert secret not in info_and_up
        assert not re.search(r"rsm_(at|rt|ac)_", info_and_up)
