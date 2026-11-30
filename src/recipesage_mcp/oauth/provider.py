"""OAuth 2.1 authorization server in front of RecipeSage's email + password login (http mode).

The MCP SDK serves the protocol endpoints (`/.well-known/*`, `/authorize`, `/token`, `/register`, `/revoke`),
including PKCE (S256) and Dynamic Client Registration. This module supplies the parts specific to us:

1. `/authorize` records the request and sends the browser to our `/login` page.
2. `/login` takes the user's RecipeSage email and password, exchanges them for a RecipeSage session
   (`users/login`) and redirects back to the client with a one-time code. The password is never stored.
3. `/token` turns the code into a *grant*: our own opaque access + refresh tokens, linked to the
   encrypted RecipeSage session. Refreshing checks the RecipeSage session is still valid.
4. Each tool call resolves its access token to a grant and calls RecipeSage as that user.
   If RecipeSage rejects the session, the grant is deleted, so the client has to sign in again.

See docs/decisions/0002-http-oauth.md.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import functools
import json
import logging
import time
from typing import TYPE_CHECKING, Any, TypeVar
from urllib.parse import urlparse

import anyio
import anyio.to_thread
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    IdentityAssertionParams,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response

from ..api import RecipeSageAuthError, RecipeSageClient, RecipeSageError
from ..config import LOOPBACK_HOSTS, Settings
from .crypto import ACCESS_PREFIX, CODE_PREFIX, REFRESH_PREFIX, DecryptionError, TokenCipher, new_token, token_hash
from .pages import SECURITY_HEADERS, LoginView, login_page, message_page
from .ratelimit import FailureLimiter
from .store import AuthStore, CodeRow, NewGrant

if TYPE_CHECKING:
    from mcp.server.mcpserver import Context, MCPServer

log = logging.getLogger(__name__)

T = TypeVar("T")

SCOPE = "recipes"
MCP_PATH = "/mcp"
ACCESS_TTL = 60 * 60
REFRESH_TTL = 30 * 24 * 60 * 60
CODE_TTL = 5 * 60
LOGIN_TTL = 10 * 60
MAINTENANCE_INTERVAL = 10 * 60
MAX_CLIENTS = 5000
COOKIE_PREFIX = "rsmcp_signin_"

INVALID_LOGIN = "Invalid email or password."
SESSION_ENDED = "Your RecipeSage session has ended. Reconnect this connector to sign in again."
EXPIRED_TITLE = "Sign-in link expired"
EXPIRED_TEXT = "This sign-in link has expired or was already used. Go back to your app and connect again."
OTHER_BROWSER_TEXT = (
    "This sign-in link was opened in a different browser. Go back to your app and connect again from this browser."
)


class GrantAccessToken(AccessToken):
    grant_id: str


class GrantRefreshToken(RefreshToken):
    grant_id: str


class _FixedToken:
    """Token provider for one stored upstream session. Unlike stdio's, it doesn't register the token globally."""

    def __init__(self, token: str) -> None:
        self._token = token

    async def get_token(self) -> str:
        return self._token

    async def on_unauthorized(self, rejected_token: str) -> bool:
        return False


class GrantTokenProvider:
    """Supplies the RecipeSage session for one grant. A rejected session ends the grant."""

    def __init__(self, oauth: RecipeSageOAuthProvider, grant_id: str) -> None:
        self._oauth = oauth
        self._grant_id = grant_id

    async def get_token(self) -> str:
        token = await self._oauth.upstream_token(self._grant_id)
        if token is None:
            raise RecipeSageAuthError(SESSION_ENDED, status=401)
        return token

    async def on_unauthorized(self, rejected_token: str) -> bool:
        await self._oauth.end_grant(self._grant_id, "RecipeSage rejected the session")
        return False


@dataclass
class GrantScope:
    """What a tool call sees in http mode: the shared settings and a client acting as the signed-in user."""

    settings: Settings
    client: RecipeSageClient
    user_id: str

    async def my_user_id(self) -> str:
        return self.user_id


def access_token_from(ctx: Context[Any, Any]) -> AccessToken | None:
    """The bearer token of the HTTP request behind this tool call."""
    request = ctx.request_context.request
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict):
        user = scope.get("user")
        if isinstance(user, AuthenticatedUser):
            return user.access_token
    return get_access_token()


class RecipeSageOAuthProvider:
    """Implements the SDK's `OAuthAuthorizationServerProvider` protocol plus the `/login` page."""

    def __init__(
        self,
        settings: Settings,
        store: AuthStore,
        client: RecipeSageClient,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if settings.token_encryption_key is None:
            raise ValueError("TOKEN_ENCRYPTION_KEY is required in http mode")
        self.settings = settings
        self.store = store
        self.client = client
        self._clock = clock
        self._cipher = TokenCipher(settings.token_encryption_key.get_secret_value())
        self.ip_failures = FailureLimiter(max_failures=20, window_seconds=15 * 60)
        self.email_failures = FailureLimiter(max_failures=5, window_seconds=15 * 60)
        self.public = settings.public_base
        self.resource_url = self.public + MCP_PATH
        self._secure_cookies = self.public.startswith("https://")
        target = urlparse(settings.web_base or settings.api_base)
        self.instance = target.netloc or target.path

    # plumbing

    def _now(self) -> int:
        return int(self._clock())

    async def _db(self, fn: Callable[..., T], *args: Any) -> T:
        return await anyio.to_thread.run_sync(functools.partial(fn, *args))

    def auth_settings(self) -> AuthSettings:
        # Validated from strings so a bare-origin issuer keeps its exact form (no trailing slash): RFC 8414
        # issuer comparison is exact, and AuthSettings only preserves the empty path for string input.
        return AuthSettings.model_validate(
            {
                "issuer_url": self.public,
                "resource_server_url": self.resource_url,
                # Tokens are bound to this server when issued (see `authorize`), so the bearer check needn't repeat it.
                "validate_token_resource": False,
                "client_registration_options": ClientRegistrationOptions(
                    enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]
                ),
                "revocation_options": RevocationOptions(enabled=True),
                "required_scopes": None,
            }
        )

    def transport_security(self) -> TransportSecuritySettings:
        """Accept the public hostname (behind the reverse proxy) and loopback; reject other Host headers."""
        public = urlparse(self.public)
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[public.netloc, "127.0.0.1:*", "localhost:*", "[::1]:*"],
            allowed_origins=[
                f"{public.scheme}://{public.netloc}",
                "https://claude.ai",
                "https://claude.com",
                "http://localhost:*",
                "http://127.0.0.1:*",
            ],
        )

    def install_routes(self, server: MCPServer[Any]) -> None:
        server.custom_route("/login", methods=["GET"])(self.login_form)
        server.custom_route("/login", methods=["POST"])(self.login_submit)
        server.custom_route("/healthz", methods=["GET"])(self.health)

    async def health(self, request: Request) -> Response:
        return PlainTextResponse("ok", headers={"Cache-Control": "no-store"})

    # policy

    def redirect_problem(self, uri: str) -> str | None:
        parsed = urlparse(uri)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        if not scheme or scheme in {"javascript", "data", "file", "vbscript", "blob"}:
            return "unsupported redirect URI scheme"
        if scheme == "http" and host not in LOOPBACK_HOSTS:
            return "http redirect URIs are only allowed for localhost; use https"
        if parsed.fragment:
            return "redirect URIs must not contain a fragment"
        allowed = self.settings.allowed_redirect_hosts
        if allowed and host not in allowed:
            return f"redirects to {host or scheme + ':'} are not allowed on this server"
        return None

    def account_allowed(self, email: str, user_id: str) -> bool:
        emails, ids = self.settings.allowed_emails, self.settings.allowed_user_ids
        if not emails and not ids:
            return True
        return email.lower() in emails or user_id in ids

    # clients (Dynamic Client Registration)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = await self._db(self.store.get_client, client_id)
        return None if info is None else OAuthClientInformationFull.model_validate_json(info)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            problem = self.redirect_problem(str(uri))
            if problem:
                raise RegistrationError("invalid_redirect_uri", problem)
        if await self._db(self.store.count_clients) >= MAX_CLIENTS:
            log.warning("Refused client registration: limit of %d clients reached", MAX_CLIENTS)
            raise RegistrationError("invalid_client_metadata", "This server can't register more clients.")
        assert client_info.client_id is not None  # noqa: S101 - the SDK assigns it before calling us
        await self._db(self.store.add_client, client_info.client_id, client_info.model_dump_json(), self._now())
        log.info("Registered OAuth client %s (%r)", client_info.client_id, client_info.client_name)

    # authorization

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        problem = self.redirect_problem(str(params.redirect_uri))
        if problem:
            raise AuthorizeError("unauthorized_client", problem)
        if params.resource is not None and params.resource.rstrip("/") not in {self.resource_url, self.public}:
            raise AuthorizeError("invalid_target", "Tokens from this server can only be used with this server.")
        assert client.client_id is not None  # noqa: S101
        txn = new_token()
        await self._db(
            self.store.add_pending, token_hash(txn), client.client_id, params.model_dump_json(), self._now() + LOGIN_TTL
        )
        return f"{self.public}/login?txn={txn}"

    def _cookie_name(self, txn: str) -> str:
        return COOKIE_PREFIX + token_hash(txn)[:16]

    async def _signin_context(
        self, request: Request, txn: str
    ) -> tuple[AuthorizationParams, OAuthClientInformationFull, LoginView] | Response:
        """Load a sign-in in progress and check it belongs to this browser, or return the error page."""
        if not txn:
            return message_page(EXPIRED_TITLE, EXPIRED_TEXT, 400)
        pending = await self._db(self.store.get_pending, token_hash(txn), self._now())
        client = None if pending is None else await self.get_client(pending.client_id)
        if pending is None or client is None:
            return message_page(EXPIRED_TITLE, EXPIRED_TEXT, 400)
        if pending.browser_hash is not None:
            cookie = request.cookies.get(self._cookie_name(txn))
            if cookie is None or token_hash(cookie) != pending.browser_hash:
                return message_page("Open in the same browser", OTHER_BROWSER_TEXT, 400)
        params = AuthorizationParams.model_validate_json(pending.params)
        view = LoginView(
            txn=txn,
            instance=self.instance,
            client_name=client.client_name or "An app",
            redirect_host=urlparse(str(params.redirect_uri)).netloc or str(params.redirect_uri),
        )
        return params, client, view

    async def login_form(self, request: Request) -> Response:
        txn = request.query_params.get("txn", "")
        context = await self._signin_context(request, txn)
        if isinstance(context, Response):
            return context
        _, _, view = context
        pending = await self._db(self.store.get_pending, token_hash(txn), self._now())
        if pending is not None and pending.browser_hash is not None:
            return login_page(view)  # same browser reloading the page
        browser_secret = new_token()
        if not await self._db(self.store.bind_pending, token_hash(txn), token_hash(browser_secret)):
            return message_page("Open in the same browser", OTHER_BROWSER_TEXT, 400)
        response = login_page(view)
        response.set_cookie(
            self._cookie_name(txn),
            browser_secret,
            max_age=LOGIN_TTL,
            path="/login",
            secure=self._secure_cookies,
            httponly=True,
            samesite="lax",
        )
        return response

    async def login_submit(self, request: Request) -> Response:
        form = await request.form()
        txn = str(form.get("txn") or "")
        context = await self._signin_context(request, txn)
        if isinstance(context, Response):
            return context
        params, client, view = context
        pending = await self._db(self.store.get_pending, token_hash(txn), self._now())
        if pending is None or pending.browser_hash is None:  # a POST must follow this browser's GET
            return message_page("Open in the same browser", OTHER_BROWSER_TEXT, 400)

        if form.get("action") == "cancel":
            await self._db(self.store.take_pending, token_hash(txn))
            return self._redirect(
                construct_redirect_uri(
                    str(params.redirect_uri), error="access_denied", state=params.state, iss=self.public
                ),
                txn,
            )

        email = str(form.get("email") or "").strip()
        password = str(form.get("password") or "")
        view = LoginView(view.txn, view.instance, view.client_name, view.redirect_host, email=email)
        if not email or not password:
            return login_page(_with_error(view, "Enter your email and password."), 400)

        ip_key = FailureLimiter.key("ip", request.client.host if request.client else "unknown")
        email_key = FailureLimiter.key("email", email)
        if self.ip_failures.blocked(ip_key) or self.email_failures.blocked(email_key):
            log.warning("Sign-in refused: too many recent failures")
            return login_page(_with_error(view, "Too many failed attempts. Wait 15 minutes and try again."), 429)

        try:
            data = await self.client.login(email, password, remember_secrets=False)
        except RecipeSageAuthError:
            self.ip_failures.record_failure(ip_key)
            self.email_failures.record_failure(email_key)
            log.info("Sign-in failed: invalid credentials (client %s)", client.client_id)
            return login_page(_with_error(view, INVALID_LOGIN), 401)
        except RecipeSageError as exc:
            log.warning("Sign-in failed: %s", exc)
            return login_page(_with_error(view, "Couldn't reach RecipeSage. Try again in a moment."), 503)
        finally:
            del password

        upstream = str(data["token"])
        user_id = str(data.get("userId") or "")
        account_email = str(data.get("email") or email)
        if not user_id:
            await self._logout_token(upstream)
            log.warning("Sign-in failed: RecipeSage login response had no user id")
            return login_page(_with_error(view, "RecipeSage returned an unexpected response."), 502)
        if not self.account_allowed(account_email, user_id):
            await self._logout_token(upstream)
            await self._db(self.store.take_pending, token_hash(txn))
            log.info("Sign-in refused: account %s is not on the allow-list", user_id)
            return message_page(
                "Account not allowed",
                "This RecipeSage account isn't allowed to use this server. Ask the person who runs it.",
                403,
            )
        if not await self._db(self.store.take_pending, token_hash(txn)):  # a double submit lost the race
            await self._logout_token(upstream)
            return message_page(EXPIRED_TITLE, EXPIRED_TEXT, 400)
        self.email_failures.reset(email_key)

        assert client.client_id is not None  # noqa: S101
        code = new_token(CODE_PREFIX)
        expires_at = self._now() + CODE_TTL
        details = AuthorizationCode(
            code="",
            scopes=params.scopes or (client.scope.split() if client.scope else []),
            expires_at=expires_at,
            client_id=client.client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject=user_id,
        )
        row = CodeRow(
            client_id=client.client_id,
            user_id=user_id,
            data=details.model_dump_json(exclude={"code"}),
            upstream_token=self._cipher.encrypt(upstream),
            expires_at=expires_at,
        )
        await self._db(self.store.add_code, token_hash(code), row)
        log.info("Signed in RecipeSage user %s for client %s", user_id, client.client_id)
        return self._redirect(
            construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state, iss=self.public), txn
        )

    def _redirect(self, location: str, txn: str) -> Response:
        response = RedirectResponse(location, status_code=302, headers=dict(SECURITY_HEADERS))
        response.delete_cookie(self._cookie_name(txn), path="/login", secure=self._secure_cookies, httponly=True)
        return response

    # codes and tokens

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = await self._db(self.store.get_code, token_hash(authorization_code), self._now())
        if row is None or row.client_id != client.client_id:
            return None
        return AuthorizationCode.model_validate({**json.loads(row.data), "code": authorization_code})

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        code_hash = token_hash(authorization_code.code)
        row = await self._db(self.store.get_code, code_hash, self._now())
        if row is None or row.client_id != client.client_id:
            raise TokenError("invalid_grant", "The authorization code has expired or was already used.")
        grant = NewGrant(
            grant_id=new_token(),
            client_id=row.client_id,
            user_id=row.user_id,
            scopes=authorization_code.scopes,
            resource=authorization_code.resource,
            upstream_token=row.upstream_token,
        )
        access, refresh = new_token(ACCESS_PREFIX), new_token(REFRESH_PREFIX)
        now = self._now()
        redeemed = await self._db(
            self.store.redeem_code,
            code_hash,
            grant,
            (token_hash(access), now + ACCESS_TTL),
            (token_hash(refresh), now + REFRESH_TTL),
            now,
        )
        if not redeemed:
            raise TokenError("invalid_grant", "The authorization code has expired or was already used.")
        return self._token_response(access, refresh, grant.scopes)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> GrantRefreshToken | None:
        row = await self._db(self.store.get_token, token_hash(refresh_token), "refresh", self._now())
        if row is None or row.client_id != client.client_id:
            return None
        return GrantRefreshToken(
            token=refresh_token,
            client_id=row.client_id,
            scopes=row.scopes,
            expires_at=row.expires_at,
            resource=row.resource,
            subject=row.user_id,
            grant_id=row.grant_id,
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: GrantRefreshToken, scopes: list[str]
    ) -> OAuthToken:
        token = await self.upstream_token(refresh_token.grant_id)
        if token is None:
            raise TokenError("invalid_grant", "This connection has ended; sign in again.")
        try:
            valid = await self.client.bound(_FixedToken(token)).validate_session()
        except RecipeSageError as exc:
            # RecipeSage is unreachable: keep the grant, a later refresh will check again.
            log.warning("Couldn't check the RecipeSage session while refreshing: %s", exc)
            valid = True
        if not valid:
            await self.end_grant(refresh_token.grant_id, "RecipeSage session expired")
            raise TokenError("invalid_grant", "The RecipeSage session has expired; sign in again.")
        access, refresh = new_token(ACCESS_PREFIX), new_token(REFRESH_PREFIX)
        now = self._now()
        rotated = await self._db(
            self.store.rotate,
            token_hash(refresh_token.token),
            refresh_token.grant_id,
            (token_hash(access), now + ACCESS_TTL),
            (token_hash(refresh), now + REFRESH_TTL),
        )
        if not rotated:
            raise TokenError("invalid_grant", "This refresh token was already used.")
        return self._token_response(access, refresh, refresh_token.scopes)

    @staticmethod
    def _token_response(access: str, refresh: str, scopes: list[str]) -> OAuthToken:
        return OAuthToken(
            access_token=access,
            token_type="Bearer",  # noqa: S106 - a token type, not a password
            expires_in=ACCESS_TTL,
            refresh_token=refresh,
            scope=" ".join(scopes) or None,
        )

    async def load_access_token(self, token: str) -> GrantAccessToken | None:
        row = await self._db(self.store.get_token, token_hash(token), "access", self._now())
        if row is None:
            return None
        return GrantAccessToken(
            token=token,
            client_id=row.client_id,
            scopes=row.scopes,
            expires_at=row.expires_at,
            resource=row.resource,
            subject=row.user_id,
            grant_id=row.grant_id,
        )

    async def revoke_token(self, token: GrantAccessToken | GrantRefreshToken) -> None:
        upstream = await self._db(self.store.delete_grant, token.grant_id)
        if upstream is not None:
            log.info("Connection revoked by client %s; signing out of RecipeSage", token.client_id)
            await self._logout_encrypted(upstream)

    async def exchange_identity_assertion(
        self, client: OAuthClientInformationFull, params: IdentityAssertionParams
    ) -> OAuthToken:
        """Enterprise ID-JAG grants (SEP-990) aren't offered: RecipeSage has no identity provider to trust."""
        raise TokenError("unsupported_grant_type", "This server only supports the authorization code grant.")

    # grants and upstream sessions

    async def upstream_token(self, grant_id: str) -> str | None:
        encrypted = await self._db(self.store.get_upstream_token, grant_id)
        if encrypted is None:
            return None
        try:
            return self._cipher.decrypt(encrypted)
        except DecryptionError:
            await self.end_grant(grant_id, "stored session can't be decrypted (was TOKEN_ENCRYPTION_KEY changed?)")
            return None

    async def end_grant(self, grant_id: str, reason: str) -> None:
        """Delete a grant whose upstream session is gone. The client will have to sign in again."""
        if await self._db(self.store.delete_grant, grant_id) is not None:
            log.info("Ended a connection: %s", reason)

    async def _logout_encrypted(self, encrypted: bytes) -> None:
        try:
            token = self._cipher.decrypt(encrypted)
        except DecryptionError:
            return
        await self._logout_token(token)

    async def _logout_token(self, token: str) -> None:
        try:
            await self.client.bound(_FixedToken(token)).logout()
        except RecipeSageError as exc:
            log.debug("RecipeSage logout failed: %s", exc)

    async def maintenance_once(self) -> None:
        orphaned = await self._db(self.store.purge, self._now())
        for encrypted in orphaned:
            await self._logout_encrypted(encrypted)
        if orphaned:
            log.info("Cleaned up %d expired sign-ins", len(orphaned))

    async def run_maintenance(self) -> None:
        while True:
            try:
                await self.maintenance_once()
            except Exception:
                log.exception("Token store maintenance failed")
            await anyio.sleep(MAINTENANCE_INTERVAL)

    # tool calls

    def scope_for(self, ctx: Context[Any, Any]) -> GrantScope:
        token = access_token_from(ctx)
        if not isinstance(token, GrantAccessToken) or token.subject is None:
            raise ToolError("Not signed in. Reconnect this connector.")
        return GrantScope(
            settings=self.settings,
            client=self.client.bound(GrantTokenProvider(self, token.grant_id)),
            user_id=token.subject,
        )


def _with_error(view: LoginView, error: str) -> LoginView:
    return LoginView(view.txn, view.instance, view.client_name, view.redirect_host, error=error, email=view.email)
