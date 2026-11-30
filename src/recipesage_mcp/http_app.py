"""Multi-user Streamable HTTP server: the MCP endpoint at `/mcp`, OAuth endpoints and the sign-in page."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import time

from starlette.applications import Starlette

from .api import RecipeSageClient
from .config import Settings
from .oauth.provider import MCP_PATH, RecipeSageOAuthProvider
from .oauth.store import AuthStore
from .server import build_server

DB_FILENAME = "auth.sqlite3"


def build_http_app(
    settings: Settings, *, store: AuthStore | None = None, clock: Callable[[], float] = time.time
) -> Starlette:
    """The ASGI app for http mode. Its lifespan starts the MCP session manager and token-store maintenance."""
    store = store or AuthStore(Path(settings.data_dir) / DB_FILENAME)
    # One connection pool for everyone; each tool call gets a view of it bound to its user's session.
    client = RecipeSageClient(settings.api_base, None, timeout=settings.http_timeout_seconds)
    oauth = RecipeSageOAuthProvider(settings, store, client, clock=clock)
    server = build_server(settings, lambda _: client, oauth=oauth)
    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        host=settings.mcp_host,
        transport_security=oauth.transport_security(),
    )
    app.state.oauth = oauth
    return app
