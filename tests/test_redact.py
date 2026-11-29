from __future__ import annotations

import logging

import pytest

from recipesage_mcp.redact import REDACTED, RedactingFilter, redact, secrets


@pytest.mark.parametrize(
    ("text", "leak"),
    [
        ("Authorization: Bearer abc.def-ghi", "abc.def-ghi"),
        ('{"password": "pa55word!"}', "pa55word!"),
        ("GET /x?token=deadbeef123&y=1", "deadbeef123"),
        ("redirect?code=authcode999", "authcode999"),
        ("https://user:pw-secret@example.com/api", "pw-secret"),
    ],
)
def test_patterns(text: str, leak: str) -> None:
    out = redact(text)
    assert leak not in out
    assert REDACTED in out


def test_registered_secret_is_replaced() -> None:
    secrets.add("plain-registered-value")
    assert redact("value is plain-registered-value here") == f"value is {REDACTED} here"


def test_short_values_are_not_registered() -> None:
    secrets.add("abc")
    assert redact("abc") == "abc"


def test_log_filter_redacts_args_and_tracebacks(caplog: pytest.LogCaptureFixture) -> None:
    secrets.add("tok-in-a-traceback")
    logger = logging.getLogger("test.redact")
    caplog.handler.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="test.redact"):
        logger.info("calling with %s", "Bearer sekret-token-1")
        try:
            raise RuntimeError("failed with tok-in-a-traceback")
        except RuntimeError:
            logger.exception("boom")
    text = caplog.text
    assert "sekret-token-1" not in text
    assert "tok-in-a-traceback" not in text
    assert REDACTED in text
