"""Share links."""

from __future__ import annotations

from aiohttp import web
import asyncio
import services
import sharepass
from config import ARCHIVE_CHAT_ID
from dbthread import db as _db

from web.common import (
    log,
    LINK_HOURS,
    SHARE_HOURS,
    _bad,
    _safe_path,
)
from web.context import Context


def register(app: web.Application, ctx: Context) -> None:
    store = ctx.store
    username = ctx.username

    async def open_link(request):
        mid = int(request.match_info["id"])
        rec = await _db(store.get_file, mid)
        if rec is None or rec.get("deleted_at"):
            return _bad("That file no longer exists.", 404)
        token = await _db(store.get_or_create_share_token, mid, LINK_HOURS)
        hashed, _opens = await _db(store.link_info, token)
        current = await _db(store.get_file, mid)
        if hashed or current.get("share_once"):
            # Opening that link would ask for the password, or use it up. Send the file instead.
            try:
                await ctx.bot.copy_message(chat_id=ctx.owner_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except Exception:
                log.warning("could not send %s to the owner", mid, exc_info=True)
                return _bad("Could not send that file. Try again.", 502)
            return web.json_response({"url": f"https://t.me/{username}"})
        return web.json_response({"url": f"https://t.me/{username}?start=f_{token}"})

    async def share(request):
        try:
            body = await request.json()
            hours, once = int(body["hours"]), body.get("once") is True
        except (ValueError, KeyError, TypeError):
            return _bad("Bad request.")
        if hours not in SHARE_HOURS:
            return _bad("Pick 1 hour, 1 day or 7 days.")
        password = str(body.get("password") or "").strip()
        if password and not 4 <= len(password) <= 64:
            return _bad("Use a password of 4 to 64 characters.")
        hashed = await asyncio.to_thread(sharepass.hash_password, password) if password else None
        try:
            if "path" in body:
                path = _safe_path(body["path"])
                if path is None:
                    return _bad("That folder cannot be shared.", 404)
                start = "d_" + await _db(services.share_folder, store, path, hours, once)
            else:
                start = "f_" + await _db(services.share_file, store, body.get("id"), hours, once)
        except services.ServiceError as err:
            return _bad(err.message, err.status)
        if hashed:
            await _db(store.set_link_password, start[2:], hashed)
        return web.json_response({"url": f"https://t.me/{username}?start={start}"})

    async def shares(_request):
        def link(start):  # the owner can copy a link again; other screens never see the token
            return f"https://t.me/{username}?start={start}"

        files = [{"id": r["message_id"], "name": r["filename"], "expires_at": r.get("share_expires_at"),
                  "once": bool(r.get("share_once")), "url": link("f_" + r["share_token"])}
                 for r in await _db(store.active_file_shares)]
        folders = [{"path": r["path"], "expires_at": r["expires_at"], "once": bool(r["once"]),
                    "url": link("d_" + r["token"])} for r in await _db(store.active_folder_shares)]
        for item in files + folders:
            hashed, item["opens"] = await _db(store.link_info, item["url"].split("?start=")[1][2:])
            item["protected"] = bool(hashed)
        return web.json_response({"files": files, "folders": folders})

    async def revoke_share(request):
        body = await ctx.json(request)
        kind = body.get("kind") if body else None
        if kind == "file":
            mid = body.get("id")
            if not isinstance(mid, int) or isinstance(mid, bool) or await ctx.live_file(mid) is None:
                return _bad("That link no longer exists.", 404)
            await _db(services.revoke_file_share, store, mid)
        elif kind == "folder":
            path = _safe_path(body.get("path"))
            if path is None:
                return _bad("That link no longer exists.", 404)
            await _db(services.revoke_folder_share, store, path)
        else:
            return _bad("Unknown link type.")
        return web.json_response({"revoked": True})

    app.router.add_get("/api/open/{id:\\d+}", open_link)
    app.router.add_get("/api/shares", shares)
    app.router.add_post("/api/share", share)
    app.router.add_post("/api/shares/revoke", revoke_share)
