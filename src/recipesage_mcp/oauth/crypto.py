"""Token generation, hashing and at-rest encryption for http mode.

- Tokens this server issues are 256-bit random values with a recognisable prefix (`rsm_at_` access,
  `rsm_rt_` refresh, `rsm_ac_` authorization code), so log redaction and secret scanners can spot them.
  Only their SHA-256 hashes are stored. A slow hash isn't needed for random values of this size.
- RecipeSage session tokens are encrypted with Fernet (AES-128-CBC + HMAC-SHA256). The Fernet key is
  derived from `TOKEN_ENCRYPTION_KEY` with HKDF, so operators can use any long random string.
"""

from __future__ import annotations

import base64
import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ACCESS_PREFIX = "rsm_at_"
REFRESH_PREFIX = "rsm_rt_"
CODE_PREFIX = "rsm_ac_"

_HKDF_INFO = b"recipesage-mcp upstream session token encryption v1"


def new_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


def token_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class DecryptionError(Exception):
    """A stored value can't be decrypted, usually because TOKEN_ENCRYPTION_KEY changed."""


class TokenCipher:
    def __init__(self, key: str) -> None:
        derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_HKDF_INFO).derive(key.encode())
        self._fernet = Fernet(base64.urlsafe_b64encode(derived))

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode())

    def decrypt(self, ciphertext: bytes) -> str:
        try:
            return self._fernet.decrypt(ciphertext).decode()
        except InvalidToken:
            raise DecryptionError("stored token can't be decrypted with the current key") from None
