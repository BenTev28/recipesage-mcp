"""Single-user (stdio) credentials: a fixed session token, or email + password from the environment.

HTTP (multi-user) mode doesn't use this: there the server never holds a password, and an expired
upstream session fails the MCP token so the client signs in again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from .api import RecipeSageAuthError
from .redact import secrets

LoginFn = Callable[[str, str], Awaitable[dict[str, Any]]]


class StaticTokenProvider:
    """Uses a session token supplied by the operator. A 401 is final."""

    def __init__(self, token: str) -> None:
        secrets.add(token)
        self._token = token

    async def get_token(self) -> str:
        return self._token

    async def on_unauthorized(self, rejected_token: str) -> bool:
        return False


class PasswordTokenProvider:
    """Logs in lazily with env-supplied credentials, and once more if the session expires."""

    def __init__(self, email: str, password: str, login: LoginFn) -> None:
        secrets.add(password)
        self._email = email
        self._password = password
        self._login = login
        self._token: str | None = None
        self._lock = asyncio.Lock()

    async def get_token(self) -> str:
        async with self._lock:
            if self._token is None:
                await self._refresh()
            assert self._token is not None  # noqa: S101 - set by _refresh or it raised
            return self._token

    async def on_unauthorized(self, rejected_token: str) -> bool:
        async with self._lock:
            if self._token != rejected_token:
                return True  # another call already refreshed it
            self._token = None
            try:
                await self._refresh()
            except RecipeSageAuthError:
                return False
            return True

    async def _refresh(self) -> None:
        data = await self._login(self._email, self._password)
        self._token = data["token"]
