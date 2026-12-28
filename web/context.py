"""What every route group needs, plus the checks they share."""

from __future__ import annotations

from dataclasses import dataclass

from aiohttp import web
from dbthread import db as _db
from store import Store

from web.common import (
    MAX_BATCH,
    _bad,
)


@dataclass
class Context:
    bot: object
    store: Store
    username: str
    bot_token: str
    owner_id: int = 0

    async def batch(self, request, trashed: bool = False) -> tuple[list[int], dict] | web.Response:
        """Read and check the file IDs of a change. Returns (ids, body) or an error response.

        With ``trashed`` the files must be in Trash; otherwise they must be live.
        """
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return _bad("Bad request.")
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not ids or len(ids) > MAX_BATCH:
            return _bad(f"Choose between 1 and {MAX_BATCH} files.")
        if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            return _bad("Bad file IDs.")
        unique = list(dict.fromkeys(ids))
        for mid in unique:
            rec = await _db(self.store.get_file, mid)
            if rec is None or bool(rec.get("deleted_at")) != trashed:
                return _bad("Some files changed. Reopen the drive and try again.", 409)
        return unique, body

    async def json(self, request) -> dict | None:
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return None
        return body if isinstance(body, dict) else None

    async def live_file(self, mid: int) -> dict | None:
        rec = await _db(self.store.get_file, mid)
        return rec if rec is not None and not rec.get("deleted_at") else None
