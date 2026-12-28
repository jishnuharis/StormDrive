"""Creating, renaming, moving, copying and trashing folders."""

from __future__ import annotations

import asyncio
from aiohttp import web
from telegram.error import RetryAfter, TelegramError
import services
from dbthread import db as _db
from config import ARCHIVE_CHAT_ID
from paths import child_path, parent_path
from store import now_ist_iso

from web.common import (
    FOLDER_ICONS,
    valid_folder_color,
    _bad,
    _clean_name,
    _safe_path,
)
from web.context import Context


def register(app: web.Application, ctx: Context) -> None:
    bot, store = ctx.bot, ctx.store
    copy_lock = asyncio.Lock()

    async def create_folder(request):
        body = await ctx.json(request)
        parent = _safe_path(body.get("parent") if body else None)
        name = _clean_name(body.get("name") if body else None)
        if parent is None or not await _db(store.folder_exists, parent):
            return _bad("That folder does not exist.", 404)
        if name is None:
            return _bad("Enter a folder name without slashes, up to 200 characters.")
        path = child_path(parent, name)
        if await _db(store.folder_exists, path):
            return _bad("A folder with that name already exists.", 409)
        await _db(store.create_folder, path)
        color = body.get("color") if body else None
        icon_name = body.get("icon") if body else None
        if valid_folder_color(color) and icon_name in FOLDER_ICONS:
            await _db(store.set_folder_style, path, color, icon_name)
        return web.json_response({"path": path})

    async def style_folder(request):
        body = await ctx.json(request)
        path = _safe_path(body.get("path") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder no longer exists.", 404)
        color, icon_name = body.get("color"), body.get("icon")
        if not valid_folder_color(color) or icon_name not in FOLDER_ICONS:
            return _bad("Unknown colour or icon.")
        await _db(store.set_folder_style, path, color, icon_name)
        return web.json_response({"path": path})

    async def rename_folder(request):
        body = await ctx.json(request)
        path = _safe_path(body.get("path") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be renamed.", 404)
        name = _clean_name(body.get("name"))
        if name is None:
            return _bad("Enter a folder name without slashes, up to 200 characters.")
        try:
            await _db(store.rename_folder, path, child_path(parent_path(path), name))
        except ValueError as exc:
            return _bad(str(exc), 409)
        return web.json_response({"path": child_path(parent_path(path), name)})

    async def move_folder(request):
        body = await ctx.json(request)
        path = _safe_path(body.get("path") if body else None)
        dest = _safe_path(body.get("dest") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be moved.", 404)
        if dest is None or (dest != "Root" and not await _db(store.folder_exists, dest)):
            return _bad("That destination no longer exists.", 404)
        new_path = child_path(dest, path.rsplit("/", 1)[-1])
        if new_path == path:
            return _bad("The folder is already there.", 409)
        try:
            await _db(store.rename_folder, path, new_path)
        except ValueError as exc:
            return _bad(str(exc), 409)
        return web.json_response({"path": new_path})

    async def _copy_message(mid):
        for attempt in (1, 2):
            try:
                return await bot.copy_message(
                    chat_id=ARCHIVE_CHAT_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except RetryAfter as exc:
                retry = exc.retry_after
                wait = retry.total_seconds() if hasattr(retry, "total_seconds") else retry
                if attempt == 2 or wait > 60:
                    raise
                await asyncio.sleep(wait)

    async def copy_folder(request):
        body = await ctx.json(request)
        path = _safe_path(body.get("path") if body else None)
        dest = _safe_path(body.get("dest") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be copied.", 404)
        if dest is None or (dest != "Root" and not await _db(store.folder_exists, dest)):
            return _bad("That destination no longer exists.", 404)
        if dest == path or dest.startswith(path + "/"):
            return _bad("A folder cannot be copied into itself.", 409)
        if copy_lock.locked():
            return _bad("Another folder copy is still running.", 409)
        async with copy_lock:
            new_path = child_path(dest, path.rsplit("/", 1)[-1])
            if await _db(store.folder_exists, new_path):
                return _bad("A folder with that name is already there.", 409)
            inside = lambda p: p == path or p.startswith(path + "/")
            files = [r for r in await _db(store.all_files) if inside(r["folder"])]
            if len(files) > 50:
                return _bad("Folder copy is limited to 50 files. Copy a smaller subfolder.", 413)
            for folder in sorted(p for p in await _db(store.all_folder_paths) if inside(p)):
                await _db(store.ensure_folder, new_path + folder[len(path):])
            for done, rec in enumerate(files):
                try:
                    sent = await _copy_message(rec["message_id"])
                except TelegramError:
                    return _bad(f"Telegram stopped after {done} of {len(files)} files. "
                                "Trash the partial copy before retrying.", 502)
                await _db(store.add_file, {
                    **rec, "message_id": sent.message_id,
                    "folder": new_path + rec["folder"][len(path):], "stored_at": now_ist_iso(),
                    "favourite": False, "share_token": None, "share_expires_at": None, "share_once": 0})
        return web.json_response({"path": new_path, "copied": len(files)})

    async def trash_folder(request):
        body = await ctx.json(request)
        path = _safe_path(body.get("path") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be moved to Trash.", 404)
        return web.json_response({"trashed": len(await _db(services.trash_folder, store, path))})

    app.router.add_post("/api/folder/create", create_folder)
    app.router.add_post("/api/folder/style", style_folder)
    app.router.add_post("/api/folder/rename", rename_folder)
    app.router.add_post("/api/folder/trash", trash_folder)
    app.router.add_post("/api/folder/move", move_folder)
    app.router.add_post("/api/folder/copy", copy_folder)
