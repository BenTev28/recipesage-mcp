"""SQLite storage for http mode: registered clients, sign-ins in progress, codes, grants and tokens.

Nothing secret is stored in the clear:
- issued codes and tokens, and sign-in transaction ids, are stored as SHA-256 hashes;
- RecipeSage session tokens are stored encrypted (`TokenCipher`), never logged;
- passwords are never stored at all.

A *grant* is one completed sign-in by one user for one client. It owns the encrypted RecipeSage session
and the current access and refresh tokens. Revoking a grant deletes all of them.

The methods are synchronous and short; the provider calls them from a worker thread.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import threading

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS clients (
    client_id TEXT PRIMARY KEY,
    info TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pending (
    txn_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    params TEXT NOT NULL,
    browser_hash TEXT,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    data TEXT NOT NULL,
    upstream_token BLOB NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS grants (
    grant_id TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    scopes TEXT NOT NULL,
    resource TEXT,
    upstream_token BLOB NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
    grant_id TEXT NOT NULL REFERENCES grants(grant_id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS tokens_grant ON tokens(grant_id);
"""


@dataclass(frozen=True)
class Pending:
    client_id: str
    params: str
    browser_hash: str | None
    expires_at: int


@dataclass(frozen=True)
class CodeRow:
    client_id: str
    user_id: str
    data: str
    upstream_token: bytes
    expires_at: int


@dataclass(frozen=True)
class TokenRow:
    grant_id: str
    client_id: str
    user_id: str
    scopes: list[str]
    resource: str | None
    expires_at: int


@dataclass(frozen=True)
class NewGrant:
    grant_id: str
    client_id: str
    user_id: str
    scopes: list[str]
    resource: str | None
    upstream_token: bytes


class AuthStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            directory = Path(path).parent
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            Path(path).touch(mode=0o600, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.executescript(SCHEMA)
        self._db.execute("PRAGMA journal_mode = WAL" if str(path) != ":memory:" else "PRAGMA journal_mode = MEMORY")
        if str(path) != ":memory:":
            os.chmod(path, 0o600)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    # clients

    def add_client(self, client_id: str, info: str, now: int) -> None:
        with self._tx() as db:
            db.execute("INSERT INTO clients VALUES (?, ?, ?)", (client_id, info, now))

    def get_client(self, client_id: str) -> str | None:
        with self._tx() as db:
            row = db.execute("SELECT info FROM clients WHERE client_id = ?", (client_id,)).fetchone()
        return None if row is None else str(row[0])

    def count_clients(self) -> int:
        with self._tx() as db:
            return int(db.execute("SELECT count(*) FROM clients").fetchone()[0])

    # sign-ins in progress

    def add_pending(self, txn_hash: str, client_id: str, params: str, expires_at: int) -> None:
        with self._tx() as db:
            db.execute("INSERT INTO pending VALUES (?, ?, ?, NULL, ?)", (txn_hash, client_id, params, expires_at))

    def get_pending(self, txn_hash: str, now: int) -> Pending | None:
        with self._tx() as db:
            row = db.execute(
                "SELECT client_id, params, browser_hash, expires_at FROM pending WHERE txn_hash = ? AND expires_at > ?",
                (txn_hash, now),
            ).fetchone()
        return None if row is None else Pending(*row)

    def bind_pending(self, txn_hash: str, browser_hash: str) -> bool:
        """Tie a sign-in to the first browser that opens it. False if another browser already has."""
        with self._tx() as db:
            cursor = db.execute(
                "UPDATE pending SET browser_hash = ? WHERE txn_hash = ? AND browser_hash IS NULL",
                (browser_hash, txn_hash),
            )
            return cursor.rowcount == 1

    def take_pending(self, txn_hash: str) -> bool:
        """Consume a sign-in (single use). False if it was already consumed."""
        with self._tx() as db:
            return db.execute("DELETE FROM pending WHERE txn_hash = ?", (txn_hash,)).rowcount == 1

    # authorization codes

    def add_code(self, code_hash: str, row: CodeRow) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO codes VALUES (?, ?, ?, ?, ?, ?)",
                (code_hash, row.client_id, row.user_id, row.data, row.upstream_token, row.expires_at),
            )

    def get_code(self, code_hash: str, now: int) -> CodeRow | None:
        with self._tx() as db:
            row = db.execute(
                "SELECT client_id, user_id, data, upstream_token, expires_at FROM codes "
                "WHERE code_hash = ? AND expires_at > ?",
                (code_hash, now),
            ).fetchone()
        return None if row is None else CodeRow(*row)

    def redeem_code(
        self, code_hash: str, grant: NewGrant, access: tuple[str, int], refresh: tuple[str, int], now: int
    ) -> bool:
        """Atomically consume a code and create its grant with first tokens. False if already redeemed."""
        with self._tx() as db:
            if db.execute("DELETE FROM codes WHERE code_hash = ? AND expires_at > ?", (code_hash, now)).rowcount != 1:
                return False
            db.execute(
                "INSERT INTO grants VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    grant.grant_id,
                    grant.client_id,
                    grant.user_id,
                    " ".join(grant.scopes),
                    grant.resource,
                    grant.upstream_token,
                    now,
                ),
            )
            db.execute("INSERT INTO tokens VALUES (?, 'access', ?, ?)", (access[0], grant.grant_id, access[1]))
            db.execute("INSERT INTO tokens VALUES (?, 'refresh', ?, ?)", (refresh[0], grant.grant_id, refresh[1]))
            return True

    # tokens and grants

    def get_token(self, token_hash: str, kind: str, now: int) -> TokenRow | None:
        with self._tx() as db:
            row = db.execute(
                "SELECT g.grant_id, g.client_id, g.user_id, g.scopes, g.resource, t.expires_at "
                "FROM tokens t JOIN grants g USING (grant_id) "
                "WHERE t.token_hash = ? AND t.kind = ? AND t.expires_at > ?",
                (token_hash, kind, now),
            ).fetchone()
        if row is None:
            return None
        return TokenRow(row[0], row[1], row[2], row[3].split() if row[3] else [], row[4], row[5])

    def rotate(self, old_refresh_hash: str, grant_id: str, access: tuple[str, int], refresh: tuple[str, int]) -> bool:
        """Replace a grant's tokens with a new pair. False if the old refresh token was already used."""
        with self._tx() as db:
            used = db.execute(
                "DELETE FROM tokens WHERE token_hash = ? AND kind = 'refresh' AND grant_id = ?",
                (old_refresh_hash, grant_id),
            ).rowcount
            if used != 1:
                return False
            db.execute("DELETE FROM tokens WHERE grant_id = ? AND kind = 'access'", (grant_id,))
            db.execute("INSERT INTO tokens VALUES (?, 'access', ?, ?)", (access[0], grant_id, access[1]))
            db.execute("INSERT INTO tokens VALUES (?, 'refresh', ?, ?)", (refresh[0], grant_id, refresh[1]))
            return True

    def get_upstream_token(self, grant_id: str) -> bytes | None:
        with self._tx() as db:
            row = db.execute("SELECT upstream_token FROM grants WHERE grant_id = ?", (grant_id,)).fetchone()
        return None if row is None else bytes(row[0])

    def delete_grant(self, grant_id: str) -> bytes | None:
        """Delete a grant and its tokens. Returns its encrypted upstream token, or None if it was gone."""
        with self._tx() as db:
            row = db.execute("SELECT upstream_token FROM grants WHERE grant_id = ?", (grant_id,)).fetchone()
            if row is None:
                return None
            db.execute("DELETE FROM grants WHERE grant_id = ?", (grant_id,))
            return bytes(row[0])

    def purge(self, now: int) -> list[bytes]:
        """Delete expired sign-ins, codes and tokens, and grants left without a usable refresh token.

        Returns the encrypted upstream tokens of deleted codes and grants so the caller can log them out.
        """
        with self._tx() as db:
            db.execute("DELETE FROM pending WHERE expires_at <= ?", (now,))
            orphaned = [
                bytes(r[0]) for r in db.execute("SELECT upstream_token FROM codes WHERE expires_at <= ?", (now,))
            ]
            db.execute("DELETE FROM codes WHERE expires_at <= ?", (now,))
            db.execute("DELETE FROM tokens WHERE expires_at <= ?", (now,))
            dead = db.execute(
                "SELECT grant_id, upstream_token FROM grants g WHERE NOT EXISTS "
                "(SELECT 1 FROM tokens t WHERE t.grant_id = g.grant_id AND t.kind = 'refresh')"
            ).fetchall()
            for grant_id, upstream in dead:
                db.execute("DELETE FROM grants WHERE grant_id = ?", (grant_id,))
                orphaned.append(bytes(upstream))
        return orphaned
