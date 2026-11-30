from __future__ import annotations

import pytest

from recipesage_mcp.oauth.crypto import ACCESS_PREFIX, DecryptionError, TokenCipher, new_token, token_hash
from recipesage_mcp.oauth.ratelimit import FailureLimiter
from recipesage_mcp.redact import REDACTED, redact


def test_cipher_round_trip_and_wrong_key() -> None:
    cipher = TokenCipher("a" * 43)
    sealed = cipher.encrypt("upstream-session")
    assert b"upstream-session" not in sealed
    assert cipher.decrypt(sealed) == "upstream-session"
    with pytest.raises(DecryptionError):
        TokenCipher("b" * 43).decrypt(sealed)


def test_tokens_are_random_prefixed_and_hashed() -> None:
    a, b = new_token(ACCESS_PREFIX), new_token(ACCESS_PREFIX)
    assert a != b
    assert a.startswith("rsm_at_")
    assert len(a) > 40
    assert token_hash(a) != a
    assert len(token_hash(a)) == 64


def test_issued_tokens_are_redacted() -> None:
    token = new_token(ACCESS_PREFIX)
    assert token not in redact(f"saw {token} in a message")
    assert REDACTED in redact(f"saw {token}")
    assert "abc123" not in redact("/login?txn=abc123")


def test_failure_limiter_window() -> None:
    limiter = FailureLimiter(max_failures=3, window_seconds=60)
    key = FailureLimiter.key("email", " Cook@Example.com ")
    assert key == FailureLimiter.key("email", "cook@example.com")
    assert "cook" not in key
    for t in (0, 1, 2):
        assert not limiter.blocked(key, now=t)
        limiter.record_failure(key, now=t)
    assert limiter.blocked(key, now=3)
    assert not limiter.blocked(key, now=61)  # the first failure has aged out
    limiter.reset(key)
    assert not limiter.blocked(key, now=62)
