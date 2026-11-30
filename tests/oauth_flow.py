"""Drives the http-mode OAuth flow the way a connector (and its user's browser) would. Shared by unit and
integration tests."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import secrets
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette

from recipesage_mcp.oauth.provider import RecipeSageOAuthProvider

PUBLIC = "http://localhost:8000"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


@dataclass
class Tokens:
    access: str
    refresh: str


class OAuthFlow:
    """One connector plus its user's browser (cookie jar), talking to the app in-process."""

    def __init__(self, app: Starlette) -> None:
        self.app = app
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PUBLIC)
        self.client_id = ""
        self.client_secret: str | None = None
        self.verifier = ""

    @property
    def oauth(self) -> RecipeSageOAuthProvider:
        provider: RecipeSageOAuthProvider = self.app.state.oauth
        return provider

    async def register(self, **metadata: Any) -> httpx.Response:
        body = {"redirect_uris": [REDIRECT], "client_name": "Test Connector", **metadata}
        response = await self.http.post("/register", json=body)
        if response.status_code == 201:
            self.client_id = response.json()["client_id"]
            self.client_secret = response.json().get("client_secret")
        return response

    async def authorize(self, **extra: str) -> httpx.Response:
        self.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "state-123",
            "resource": f"{PUBLIC}/mcp",
            **extra,
        }
        return await self.http.get("/authorize", params=params)

    async def open_login(self) -> str:
        """Start an authorization and open the sign-in page. Returns the transaction id."""
        response = await self.authorize()
        assert response.status_code == 302, response.text
        location = response.headers["location"]
        assert location.startswith(f"{PUBLIC}/login?txn=")
        page = await self.http.get(location)
        assert page.status_code == 200, page.text
        return parse_qs(urlparse(location).query)["txn"][0]

    async def submit(self, txn: str, email: str, password: str, **extra: str) -> httpx.Response:
        return await self.http.post("/login", data={"txn": txn, "email": email, "password": password, **extra})

    async def sign_in(self, email: str, password: str) -> str:
        """Register, authorize and sign in. Returns the authorization code."""
        if not self.client_id:
            assert (await self.register()).status_code == 201
        txn = await self.open_login()
        response = await self.submit(txn, email, password)
        assert response.status_code == 302, response.text
        query = parse_qs(urlparse(response.headers["location"]).query)
        assert query["state"] == ["state-123"]
        return query["code"][0]

    def client_auth(self) -> dict[str, str]:
        auth = {"client_id": self.client_id}
        if self.client_secret:
            auth["client_secret"] = self.client_secret
        return auth

    async def exchange(self, code: str) -> httpx.Response:
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": self.verifier,
            **self.client_auth(),
        }
        return await self.http.post("/token", data=data)

    async def tokens(self, email: str, password: str) -> Tokens:
        response = await self.exchange(await self.sign_in(email, password))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["token_type"].lower() == "bearer"
        return Tokens(body["access_token"], body["refresh_token"])

    async def refresh(self, refresh_token: str) -> httpx.Response:
        data = {"grant_type": "refresh_token", "refresh_token": refresh_token, **self.client_auth()}
        return await self.http.post("/token", data=data)

    def mcp(self, access_token: str) -> Client:
        http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.app),
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
        return Client(streamable_http_client(f"{PUBLIC}/mcp", http_client=http))
