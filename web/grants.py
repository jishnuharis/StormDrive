"""Server-side record of who may fetch a file. Kept in SQLite, so it survives a restart.

Only hashes of codes and cookies are stored, so reading the database gives nothing usable.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path

from web.common import STREAM_TTL

CODE_TTL = 60  # seconds to open a download link
DOWNLOAD_TTL = 6 * 60 * 60  # seconds the download cookie stays valid, so a long download can resume
SHARE_CODE_TTL = 60 * 60  # seconds a download button sent in a chat can be opened


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class Grants:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS grants (token TEXT PRIMARY KEY, mid INTEGER NOT NULL,"
                         " kind TEXT NOT NULL, browser TEXT, expires REAL NOT NULL)")
        self._db.execute("CREATE TABLE IF NOT EXISTS zips (key INTEGER PRIMARY KEY, ids TEXT NOT NULL, at REAL NOT NULL)")
        self._db.execute("CREATE TABLE IF NOT EXISTS crcs (mid INTEGER PRIMARY KEY, crc INTEGER NOT NULL)")

    def save_zip(self, key: int, ids: list[int]) -> None:
        self._db.execute("DELETE FROM zips WHERE at < ?", (time.time() - DOWNLOAD_TTL - CODE_TTL,))
        self._db.execute("INSERT OR REPLACE INTO zips VALUES (?, ?, ?)", (key, json.dumps(ids), time.time()))

    def zip_ids(self, key: int) -> list[int]:
        row = self._db.execute("SELECT ids FROM zips WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else []

    def crcs(self, ids: list[int]) -> dict[int, int]:
        found = {}
        for mid in ids:
            row = self._db.execute("SELECT crc FROM crcs WHERE mid = ?", (mid,)).fetchone()
            if row:
                found[mid] = row[0]
        return found

    def save_crc(self, mid: int, crc: int) -> None:
        self._db.execute("INSERT OR REPLACE INTO crcs VALUES (?, ?)", (mid, crc))

    def _issue(self, mid: int, kind: str, browser: str | None, ttl: int) -> str:
        self._db.execute("DELETE FROM grants WHERE expires <= ?", (time.time(),))
        token = secrets.token_urlsafe(32)
        self._db.execute("INSERT INTO grants VALUES (?, ?, ?, ?, ?)",
                         (_hash(token), mid, kind, browser, time.time() + ttl))
        return token

    def new_code(self, mid: int, ttl: int = CODE_TTL) -> str:
        """A one-time download code."""
        return self._issue(mid, "code", None, ttl)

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
