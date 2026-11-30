"""Entry point: `recipesage-mcp` or `python -m recipesage_mcp`."""

from __future__ import annotations

import logging
import sys

from .api import RecipeSageClient
from .config import ConfigError, Settings, Transport, load_settings
from .redact import install_log_redaction, secrets
from .server import build_server
from .stdio_auth import PasswordTokenProvider, StaticTokenProvider

log = logging.getLogger("recipesage_mcp")


def stdio_client(settings: Settings) -> RecipeSageClient:
    """One RecipeSage client for the single configured user."""
    client: RecipeSageClient
    if settings.recipesage_session_token is not None:
        tokens: StaticTokenProvider | PasswordTokenProvider = StaticTokenProvider(
            settings.recipesage_session_token.get_secret_value()
        )
    else:
        assert settings.recipesage_email is not None  # noqa: S101 - guaranteed by Settings validation
        assert settings.recipesage_password is not None  # noqa: S101
        # Late-bound: login is an unauthenticated call on the same client.
        tokens = PasswordTokenProvider(
            settings.recipesage_email,
            settings.recipesage_password.get_secret_value(),
            lambda email, password: client.login(email, password),
        )
    client = RecipeSageClient(settings.api_base, tokens, timeout=settings.http_timeout_seconds)
    return client


def run_http(settings: Settings) -> None:
    import uvicorn

    from .http_app import build_http_app

    log.info("Starting recipesage-mcp (http) on %s:%s for %s", settings.mcp_host, settings.mcp_port, settings.api_base)
    uvicorn.run(
        build_http_app(settings),
        host=settings.mcp_host,
        port=settings.mcp_port,
        # Behind a reverse proxy: trust X-Forwarded-For/-Proto only from the configured proxy addresses,
        # so rate limits see the real client IP.
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
        # Use the root logger (and so its redaction filter) instead of uvicorn's own handlers.
        log_config=None,
        log_level=settings.log_level.lower(),
        # Access logs carry URLs (sign-in links include a one-time id); only at DEBUG.
        access_log=settings.log_level == "DEBUG",
        server_header=False,
    )


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"recipesage-mcp: {exc}\nSee docs/configuration.md.", file=sys.stderr)
        sys.exit(2)

    install_log_redaction(settings.log_level)
    for secret in (settings.recipesage_password, settings.recipesage_session_token, settings.token_encryption_key):
        if secret is not None:
            secrets.add(secret.get_secret_value())

    if settings.mcp_transport is Transport.HTTP:
        run_http(settings)
        return

    log.info("Starting recipesage-mcp (stdio) for %s", settings.api_base)
    build_server(settings, stdio_client).run("stdio")


if __name__ == "__main__":
    main()
