"""Server-side record of who may fetch a file. Kept in SQLite, so it survives a restart.

Only hashes of codes and cookies are stored, so reading the database gives nothing usable.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from pathlib import Path

from web.common import STREAM_TTL

CODE_TTL = 60  # seconds to open a download link
DOWNLOAD_TTL = 2 * 60  # seconds the download cookie stays valid


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class Grants:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS grants (token TEXT PRIMARY KEY, mid INTEGER NOT NULL,"
                         " kind TEXT NOT NULL, browser TEXT, expires REAL NOT NULL)")

    def _issue(self, mid: int, kind: str, browser: str | None, ttl: int) -> str:
        self._db.execute("DELETE FROM grants WHERE expires <= ?", (time.time(),))
        token = secrets.token_urlsafe(32)
        self._db.execute("INSERT INTO grants VALUES (?, ?, ?, ?, ?)",
                         (_hash(token), mid, kind, browser, time.time() + ttl))
        return token

    def new_code(self, mid: int) -> str:
        """A one-time download code."""
        return self._issue(mid, "code", None, CODE_TTL)

    def redeem(self, mid: int, code: str, agent: str) -> str | None:
        """Use up a code. Returns a download cookie bound to this browser, or None."""
        used = self._db.execute("DELETE FROM grants WHERE token = ? AND mid = ? AND kind = 'code' AND expires > ?",
                                (_hash(code), mid, time.time())).rowcount
        return self._issue(mid, "download", _hash(agent), DOWNLOAD_TTL) if used == 1 else None

    def view(self, mid: int) -> str:
        """A playback cookie. Not bound: some phones play media under a different User-Agent."""
        return self._issue(mid, "view", None, STREAM_TTL)

    def check(self, mid: int, kind: str, token: str, agent: str = "") -> bool:
        row = self._db.execute("SELECT browser FROM grants WHERE token = ? AND mid = ? AND kind = ? AND expires > ?",
                               (_hash(token), mid, kind, time.time())).fetchone()
        return row is not None and row[0] in (None, _hash(agent))

    def cancel_all(self) -> None:
        self._db.execute("DELETE FROM grants")
