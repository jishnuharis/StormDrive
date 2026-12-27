"""Uploads waiting to be stored, kept on disk so a restart does not lose them.

This is a separate file from the main database, so backups and /restore never
replay old uploads.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing

log = logging.getLogger(__name__)


def _run(sql: str, args: tuple = ()):
    """Run one statement. A queue problem must never stop an upload."""
    import config

    try:
        with closing(sqlite3.connect(config.DATA_DIR / "upload_queue.sqlite")) as con, con:
            con.execute("CREATE TABLE IF NOT EXISTS queue ("
                        "id INTEGER PRIMARY KEY, message TEXT, folder TEXT, force INTEGER)")
            cur = con.execute(sql, args)
            return cur.fetchall() if cur.description else cur.lastrowid
    except sqlite3.Error:
        log.warning("upload queue could not be updated", exc_info=True)
        return None


def add(message_json: str, folder: str, force: bool) -> int | None:
    return _run("INSERT INTO queue (message, folder, force) VALUES (?, ?, ?)",
                (message_json, folder, int(force)))


def remove(row_id: int | None) -> None:
    if row_id is not None:
        _run("DELETE FROM queue WHERE id = ?", (row_id,))


def clear() -> None:
    _run("DELETE FROM queue")


def pending() -> list[tuple]:
    return _run("SELECT id, message, folder, force FROM queue ORDER BY id") or []
