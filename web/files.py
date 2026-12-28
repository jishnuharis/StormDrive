"""Changes to files, Trash and backups."""

from __future__ import annotations

from errors import friendly
from pathlib import Path
from aiohttp import web
from telegram.error import TelegramError
import services
from dbthread import db as _db
from archive import backup_ages, backup_health, send_backup
from config import ARCHIVE_CHAT_ID
from media import classify_by_extension
from store import now_ist_iso

from web.common import (
    log,
    _file_json,
    _bad,
    _clean_name,
    _clean_tags,
    _safe_path,
)
from web.context import Context

TRASH_PAGE = 500


def register(app: web.Application, ctx: Context) -> None:
    bot, store = ctx.bot, ctx.store

    async def file_details(request):
        if (seen := await ctx.live_file(int(request.match_info["id"]))):
            await _db(store.record_open, seen["message_id"])
        rec = await ctx.live_file(int(request.match_info["id"]))
        if rec is None:
            return _bad("That file no longer exists.", 404)
        info = _file_json(rec)
        info.update({
            "folder": rec["folder"], "note": rec.get("note") or "",
            "duration": rec.get("duration"), "size_known": rec.get("file_size") is not None,
        })
        return web.json_response(info)

    async def mark_opened(request):
        body = await ctx.json(request)
        mid = body.get("id") if body else None
        rec = await ctx.live_file(mid) if isinstance(mid, int) and not isinstance(mid, bool) else None
        if rec is None:
            return _bad("That file no longer exists.", 404)
        await _db(store.record_open, rec["message_id"])
        return web.json_response({"ok": True})

    async def rename_file(request):
        body = await ctx.json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await ctx.live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        rec = await ctx.live_file(mid)
        name = _clean_name(body.get("name"))
        if name is None:
            return _bad("Enter a name without slashes, up to 200 characters.")
        suffix = Path(rec["filename"]).suffix
        if suffix and classify_by_extension(name) == "other" and not name.lower().endswith(suffix.lower()):
            name = _clean_name(name + suffix) or name
        if await _db(store.name_taken, rec["folder"], name, mid):
            return _bad("A file with that name is already in this folder.", 409)
        await _db(store.update_file, mid, filename=name)
        return web.json_response({"name": name})

    async def set_tags(request):
        body = await ctx.json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await ctx.live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        tags = _clean_tags(body.get("tags"))
        if tags is None:
            return _bad("Use up to 20 tags, each up to 30 characters, without commas.")
        await _db(store.set_tags, mid, tags)
        return web.json_response({"tags": tags})

    async def set_favourite(request):
        body = await ctx.json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await ctx.live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        on = bool(body.get("on"))
        await _db(store.update_file, mid, favourite=on)
        return web.json_response({"favourite": on})

    async def set_note(request):
        body = await ctx.json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await ctx.live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        note = body.get("note", "")
        if not isinstance(note, str) or len(note) > 500:
            return _bad("Notes can be up to 500 characters.")
        await _db(store.update_file, mid, note=note.strip() or None)
        return web.json_response({"note": note.strip()})

    async def set_type(request):
        try:
            body = await request.json()
            mid, kind = body["id"], body["type"]
        except (ValueError, KeyError, TypeError):
            return _bad("Bad request.")
        rec = await _db(store.get_file, mid) if type(mid) is int else None
        if rec is None or rec.get("deleted_at"):
            return _bad("That file no longer exists.", 404)
        if kind not in ("photo", "video", "document", "audio", "other"):
            return _bad("Unknown file type.")
        await _db(store.update_file, mid, type=kind)
        return web.json_response({"type": kind})

    async def move(request):
        checked = await ctx.batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, body = checked
        dest = _safe_path(body.get("dest"))
        if dest is None or not await _db(store.folder_exists, dest):
            return _bad("That folder does not exist.", 404)
        return web.json_response({"moved": await _db(store.move_files, ids, dest)})

    async def trash(request):
        checked = await ctx.batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, _body = checked
        trashed = await _db(services.trash_files, store, ids)
        return web.json_response({"trashed": len(trashed)})

    async def trash_list(request):
        try:
            offset = max(0, int(request.query.get("offset", "0")))
        except ValueError:
            offset = 0
        everything = await _db(store.list_trash)
        items = [{
            "id": r["message_id"], "name": r["filename"],
            "folder": r.get("trash_origin") or r["folder"],
            "deleted_at": r.get("deleted_at"), "size": r.get("file_size"),
        } for r in everything[offset:offset + TRASH_PAGE]]
        return web.json_response({"files": items, "total": len(everything),
                                  "has_more": offset + TRASH_PAGE < len(everything)})

    async def restore(request):
        checked = await ctx.batch(request, trashed=True)
        if isinstance(checked, web.Response):
            return checked
        ids, _body = checked
        restored = 0
        for mid in ids:
            if await _db(services.restore_one, store, mid):
                restored += 1
        return web.json_response({"restored": restored})

    async def delete_forever(request):
        checked = await ctx.batch(request, trashed=True)
        if isinstance(checked, web.Response):
            return checked
        ids, _body = checked
        deleted, kept = await services.delete_forever(bot, ARCHIVE_CHAT_ID, store, ids)
        return web.json_response({"deleted": len(deleted), "left_in_archive": len(kept)})

    async def bulk(request):
        checked = await ctx.batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, body = checked
        action = body.get("action")
        if action == "favourite":
            for mid in ids:
                await _db(store.update_file, mid, favourite=1)
        elif action == "rename":
            base = _clean_name(body.get("name"), 180)
            if base is None:
                return _bad("That name cannot be used.")
            stem, dot, ext = base.rpartition(".")
            if not dot:
                stem, ext = base, ""
            for n, mid in enumerate(ids, 1):
                rec = await _db(store.get_file, mid)
                suffix = dot + ext
                if not dot:
                    own = rec["filename"].rpartition(".")
                    suffix = own[1] + own[2] if own[0] else ""
                name = f"{stem} {n}{suffix}" if len(ids) > 1 else stem + suffix
                if name != rec["filename"]:
                    await _db(store.update_file, mid, filename=await _db(store.unique_name, rec["folder"], rec["type"], name))
        elif action == "copy":
            dest = _safe_path(body.get("dest"))
            if dest is None or not await _db(store.folder_exists, dest):
                return _bad("That folder does not exist.", 404)
            for done, mid in enumerate(ids):
                rec = await _db(store.get_file, mid)
                try:
                    sent = await bot.copy_message(
                        chat_id=ARCHIVE_CHAT_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
                except TelegramError:
                    return _bad(f"Telegram stopped after {done} of {len(ids)} copies.", 502)
                await _db(store.add_file, {
                    **rec, "message_id": sent.message_id, "folder": dest, "stored_at": now_ist_iso(),
                    "favourite": False, "share_token": None, "share_expires_at": None, "share_once": 0})
        else:
            return _bad("Unknown action.")
        return web.json_response({"done": len(ids)})

    async def pin(request):
        try:
            path = _safe_path((await request.json())["path"])
        except (ValueError, KeyError, TypeError):
            return _bad("Bad request.")
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be pinned.", 404)
        await _db(store.toggle_pin, path)
        return web.json_response({"pinned": path in await _db(store.pins)})

    async def backup_now(_request):
        # The same snapshot the bot's /backup command sends, sent to the owner's chat.
        try:
            await send_backup(bot, store, "manual", "Manual backup from the mini app.")
        except Exception as e:  # noqa: BLE001 - report any failure to the page
            log.exception("manual backup failed")
            return _bad(f"Backup failed. {friendly(e)}", 502)
        return web.json_response({"ok": True, "backups": [{"status": s, "age": a} for s, a in zip(backup_health(), backup_ages())]})

    app.router.add_post("/api/move", move)
    app.router.add_post("/api/trash", trash)
    app.router.add_get("/api/file/{id:\\d+}", file_details)
    app.router.add_post("/api/opened", mark_opened)
    app.router.add_post("/api/rename", rename_file)
    app.router.add_post("/api/tags", set_tags)
    app.router.add_post("/api/favourite", set_favourite)
    app.router.add_post("/api/note", set_note)
    app.router.add_get("/api/trash", trash_list)
    app.router.add_post("/api/trash/delete", delete_forever)
    app.router.add_post("/api/restore", restore)
    app.router.add_post("/api/pin", pin)
    app.router.add_post("/api/backup", backup_now)
    app.router.add_post("/api/type", set_type)
    app.router.add_post("/api/bulk", bulk)
