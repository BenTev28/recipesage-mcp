from __future__ import annotations

import pytest

from recipesage_mcp.config import ConfigError, Transport, load_settings

from .conftest import API, WEB


def test_stdio_with_token(settings) -> None:
    assert settings.mcp_transport is Transport.STDIO
    assert settings.api_base == API
    assert settings.recipe_link("abc") == f"{WEB}/#/recipe/abc"
    assert settings.enable_write_tools is True
    assert settings.enable_delete_tools is False


def test_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RECIPESAGE_API_URL", API + "/")
    monkeypatch.setenv("RECIPESAGE_EMAIL", "user@example.com")
    monkeypatch.setenv("RECIPESAGE_PASSWORD", "hunter2-password")
    monkeypatch.setenv("ALLOWED_EMAILS", " A@example.com , b@example.com,")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    s = load_settings()
    assert s.api_base == API
    assert s.allowed_emails == ["a@example.com", "b@example.com"]
    assert s.log_level == "DEBUG"
    assert s.recipe_link("x") is None  # no web URL configured


def test_reads_dotenv_file(tmp_path) -> None:
    (tmp_path / ".env").write_text(f"RECIPESAGE_API_URL={API}\nRECIPESAGE_SESSION_TOKEN=from-dotenv-file\n")
    s = load_settings()
    assert s.recipesage_session_token is not None
    assert s.recipesage_session_token.get_secret_value() == "from-dotenv-file"


def test_missing_api_url_names_the_variable() -> None:
    with pytest.raises(ConfigError, match="RECIPESAGE_API_URL"):
        load_settings(recipesage_session_token="tok-123456")


def test_stdio_needs_credentials() -> None:
    with pytest.raises(ConfigError, match="RECIPESAGE_EMAIL and RECIPESAGE_PASSWORD"):
        load_settings(recipesage_api_url=API)


def test_http_needs_public_url_and_key() -> None:
    with pytest.raises(ConfigError, match="MCP_PUBLIC_URL, TOKEN_ENCRYPTION_KEY"):
        load_settings(recipesage_api_url=API, mcp_transport="http")


def test_rejects_compat_suffix() -> None:
    with pytest.raises(ConfigError, match="without /compat"):
        load_settings(recipesage_api_url=API + "/compat", recipesage_session_token="tok-123456")


def test_errors_never_contain_secret_values() -> None:
    secret = "super-secret-password-value"
    with pytest.raises(ConfigError) as info:
        load_settings(recipesage_api_url="not a url", recipesage_password=secret, recipesage_email="e@example.com")
    assert secret not in str(info.value)
    assert "not a url" not in str(info.value)


def test_secret_repr_is_masked(settings) -> None:
    assert "test-session-token" not in repr(settings)


def _http(**overrides: object):
    values: dict[str, object] = {
        "recipesage_api_url": API,
        "mcp_transport": "http",
        "mcp_public_url": "https://recipes-mcp.example.com",
        "token_encryption_key": "k" * 43,
    }
    values.update(overrides)
    return load_settings(**values)


def test_http_settings() -> None:
    s = _http(allowed_redirect_hosts="Claude.ai, localhost", forwarded_allow_ips="172.18.0.0/16")
    assert s.public_base == "https://recipes-mcp.example.com"
    assert s.allowed_redirect_hosts == ["claude.ai", "localhost"]
    assert s.forwarded_allow_ips == "172.18.0.0/16"


def test_http_key_must_be_long() -> None:
    with pytest.raises(ConfigError, match="TOKEN_ENCRYPTION_KEY") as err:
        _http(token_encryption_key="short-key-value")
    assert "short-key-value" not in str(err.value)


@pytest.mark.parametrize(
    "url",
    ["http://recipes-mcp.example.com", "https://example.com/mcp", "https://example.com/?x=1"],
)
def test_http_public_url_must_be_https_origin(url: str) -> None:
    with pytest.raises(ConfigError, match="MCP_PUBLIC_URL"):
        _http(mcp_public_url=url)


def test_http_public_url_allows_localhost() -> None:
    assert _http(mcp_public_url="http://localhost:8000").public_base == "http://localhost:8000"
