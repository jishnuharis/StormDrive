"""Mini App: a read-only view of the drive, opened from inside Telegram.

The bot keeps polling as before. A small web server runs in the same process
on the port Railway provides (``PORT``) and serves one page plus a JSON API.
Every API call must carry the sign-in data (``initData``) that Telegram signs
with the bot token, and only ``OWNER_ID`` is let in.

Files are opened the same way as share links: the page asks the bot for a
short-lived link, and the bot sends the file when it is opened.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
from telegram import MenuButtonWebApp, WebAppInfo

from cards import _cell_bytes
from config import BOT_TOKEN, OWNER_ID
from media import effective_type
from paths import normalize_path
from store import Store

log = logging.getLogger(__name__)

PAGE = Path(__file__).with_name("miniapp_page.html")
INIT_DATA_MAX_AGE = 24 * 60 * 60  # seconds
LINK_HOURS = 1
SEARCH_LIMIT = 200


def verify_init_data(init_data: str, bot_token: str, owner_id: int,
                     max_age: int = INIT_DATA_MAX_AGE) -> bool:
    """True only if Telegram signed ``init_data`` for this bot and the owner opened it."""
    params = dict(parse_qsl(init_data or "", keep_blank_values=True))
    received = params.pop("hash", None)
    if not received:
        return False
    check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return False
    try:
        auth_date = int(params.get("auth_date", "0"))
        user = json.loads(params.get("user", "{}"))
    except (ValueError, json.JSONDecodeError):
        return False
    if time.time() - auth_date > max_age:
        return False
    return user.get("id") == owner_id


def _file_json(rec: dict) -> dict:
    return {
        "id": rec["message_id"],
        "name": rec["filename"],
        "type": effective_type(rec),
        "size": rec.get("file_size"),
        "stored_at": rec.get("stored_at"),
        "tags": [t for t in (rec.get("tags") or "").split(",") if t],
        "favourite": bool(rec.get("favourite")),
    }


def build_web_app(bot, store: Store, username: str,
                  bot_token: str = BOT_TOKEN, owner_id: int = OWNER_ID) -> web.Application:
    @web.middleware
    async def require_owner(request, handler):
        if request.path.startswith("/api/"):
            if not verify_init_data(request.headers.get("X-Init-Data", ""), bot_token, owner_id):
                return web.json_response({"error": "not allowed"}, status=401)
        return await handler(request)

    async def page(_request):
        return web.Response(text=PAGE.read_text(encoding="utf-8"), content_type="text/html",
                            headers={"Cache-Control": "no-store"})

    async def folder(request):
        path = normalize_path(request.query.get("path", "Root"))
        sort = request.query.get("sort", "newest")
        if sort not in ("newest", "oldest", "alpha", "size"):
            sort = "newest"
        folders = []
        for name in store.list_subfolders(path):
            child = normalize_path(f"{path}/{name}")
            folders.append({"name": name, "path": child, "count": store.tree_file_count(child)})
        files = [_file_json(r) for r in store.list_files(path, sort=sort)]
        return web.json_response({"path": path, "folders": folders, "files": files})

    async def search(request):
        q = request.query.get("q", "").strip()
        if not q:
            return web.json_response({"files": []})
        found = [_file_json(r) for r in store.search(q)[:SEARCH_LIMIT]]
        return web.json_response({"files": found})

    async def thumb(request):
        rec = store.get_file(int(request.match_info["id"]))
        if rec is None or rec.get("deleted_at"):
            return web.Response(status=404)
        data = await _cell_bytes(bot, rec)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=3600"})

    async def open_link(request):
        mid = int(request.match_info["id"])
        rec = store.get_file(mid)
        if rec is None or rec.get("deleted_at"):
            return web.json_response({"error": "missing"}, status=404)
        token = store.get_or_create_share_token(mid, LINK_HOURS)
        return web.json_response({"url": f"https://t.me/{username}?start=f_{token}"})

    app = web.Application(middlewares=[require_owner])
    app.router.add_get("/", page)
    app.router.add_get("/api/folder", folder)
    app.router.add_get("/api/search", search)
    app.router.add_get("/api/thumb/{id:\\d+}", thumb)
    app.router.add_get("/api/open/{id:\\d+}", open_link)
    return app


async def start(application) -> None:
    """Start the web server beside the bot. Does nothing unless Railway sets PORT."""
    port = int(os.environ.get("PORT", "0") or 0)
    if not port:
        log.info("Mini App is off: PORT is not set")
        return
    me = await application.bot.get_me()
    web_app = build_web_app(application.bot, application.bot_data["store"], me.username)
    runner = web.AppRunner(web_app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    application.bot_data["miniapp_runner"] = runner
    public_url = os.environ.get("PUBLIC_URL", "").strip()
    if public_url:
        await application.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Drive", web_app=WebAppInfo(url=public_url)))
    log.info("Mini App listening on port %s", port)


async def stop(application) -> None:
    runner = application.bot_data.pop("miniapp_runner", None)
    if runner is not None:
        await runner.cleanup()
