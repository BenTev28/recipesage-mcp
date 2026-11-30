"""Server-rendered sign-in and error pages. Every interpolated value is HTML-escaped.

The page states which RecipeSage instance the password goes to and which app (and redirect host) is asking,
so a user can spot a link that would hand their access to someone else. It carries no RecipeSage branding.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from starlette.responses import HTMLResponse

# The form posts to this same origin, then the handler redirects to the client's redirect URI. CSP
# `form-action` would also restrict that redirect in some browsers, so it is deliberately not set.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

_STYLE = """
:root { color-scheme: light dark; --fg: #1d1d1f; --muted: #5f6368; --bg: #f6f6f4; --card: #fff; --line: #d9d9d4;
  --accent: #2f6f4f; --accent-fg: #fff; --err-bg: #fdecea; --err-fg: #8a1c12; }
@media (prefers-color-scheme: dark) { :root { --fg: #ececea; --muted: #a5a5a0; --bg: #161615; --card: #20201f;
  --line: #3a3a37; --accent: #5fae86; --accent-fg: #0f1a14; --err-bg: #3a1d1a; --err-fg: #f3b4ab; } }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 16px; background: var(--bg);
  color: var(--fg); font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { width: 100%; max-width: 400px; background: var(--card); border: 1px solid var(--line); border-radius: 12px;
  padding: 28px 24px; }
h1 { font-size: 1.3rem; margin: 0 0 4px; }
p { margin: 0 0 12px; }
.muted { color: var(--muted); font-size: .9rem; }
.who { border-left: 3px solid var(--accent); padding: 4px 0 4px 12px; margin: 16px 0; }
label { display: block; font-weight: 600; margin: 14px 0 4px; }
input[type=email], input[type=password] { width: 100%; padding: 10px 12px; font: inherit; color: inherit;
  background: transparent; border: 1px solid var(--line); border-radius: 8px; }
input:focus { outline: 2px solid var(--accent); outline-offset: 1px; }
.actions { display: flex; gap: 8px; margin-top: 20px; }
button { flex: 1; padding: 10px 14px; font: inherit; font-weight: 600; border-radius: 8px; cursor: pointer;
  border: 1px solid var(--line); background: transparent; color: inherit; }
button.primary { background: var(--accent); color: var(--accent-fg); border-color: var(--accent); }
.error { background: var(--err-bg); color: var(--err-fg); border-radius: 8px; padding: 10px 12px; margin: 12px 0; }
code { font-size: .9em; }
"""


def _page(title: str, body: str, status: int, headers: dict[str, str] | None = None) -> HTMLResponse:
    html = (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width, initial-scale=1">'
        '<meta name=robots content="noindex">'
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head><body><main>{body}</main></body></html>"
    )
    return HTMLResponse(html, status_code=status, headers={**SECURITY_HEADERS, **(headers or {})})


@dataclass(frozen=True)
class LoginView:
    txn: str
    instance: str
    client_name: str
    redirect_host: str
    error: str | None = None
    email: str = ""


def login_page(view: LoginView, status: int = 200, headers: dict[str, str] | None = None) -> HTMLResponse:
    error = f"<p class=error role=alert>{escape(view.error)}</p>" if view.error else ""
    body = f"""
<h1>Sign in to RecipeSage</h1>
<p class=muted>at <strong>{escape(view.instance)}</strong></p>
<div class=who>
  <p><strong>{escape(view.client_name)}</strong> wants to use your recipes, shopping lists and meal plans.</p>
  <p class=muted>After you sign in you'll be sent back to <code>{escape(view.redirect_host)}</code>.
  If that isn't the app you're connecting, cancel.</p>
</div>
{error}
<form method=post action="/login" autocomplete=on>
  <input type=hidden name=txn value="{escape(view.txn)}">
  <label for=email>Email</label>
  <input id=email name=email type=email required autocomplete=username value="{escape(view.email)}" autofocus>
  <label for=password>Password</label>
  <input id=password name=password type=password required autocomplete=current-password>
  <div class=actions>
    <button type=submit name=action value=cancel formnovalidate>Cancel</button>
    <button type=submit name=action value=login class=primary>Sign in</button>
  </div>
</form>
<p class=muted style="margin-top:20px">Your password is sent to RecipeSage to sign in and is not stored.
This connector is unofficial and not affiliated with RecipeSage.</p>
"""
    return _page("Sign in", body, status, headers)


def message_page(title: str, message: str, status: int, headers: dict[str, str] | None = None) -> HTMLResponse:
    body = f"<h1>{escape(title)}</h1><p>{escape(message)}</p>"
    return _page(title, body, status, headers)
