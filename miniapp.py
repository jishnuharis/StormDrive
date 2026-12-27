"""Mini App: the drive, opened from inside Telegram.

The bot keeps polling as before. A small web server runs in the same process
on the port Railway provides (``PORT``) and serves one page, its script and
stylesheet, and a JSON API.

Security:
- Every API call must carry the sign-in data (``initData``) that Telegram signs
  with the bot token. Only ``OWNER_ID`` is let in, and the data expires after an hour.
- Changes (move, Trash) are POST requests that must be JSON, so a browser page
  on another site cannot make them: a cross-site page cannot send the sign-in header.
- Every response carries a Content-Security-Policy that blocks inline script
  and styles, and nothing is sent back with CORS, so other sites can't read it.
- Requests are size-limited, file IDs are checked against the database, and a
  change may touch at most MAX_BATCH files.
- Deleting only moves files to Trash, the same as the bot. Permanent deletion stays in the bot.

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
from telegram import MenuButtonDefault, MenuButtonWebApp, WebAppInfo

from cards import _cell_bytes
from config import BOT_TOKEN, OWNER_ID
from media import effective_type
from paths import normalize_path
from store import Store

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
STATIC = {
    "/": ("miniapp_page.html", "text/html; charset=utf-8"),
    "/app.js": ("miniapp_app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("miniapp_style.css", "text/css; charset=utf-8"),
}
INIT_DATA_MAX_AGE = 60 * 60  # seconds: reopen the drive from the bot after an hour
LINK_HOURS = 1
SEARCH_LIMIT = 200
MAX_QUERY = 200
MAX_BATCH = 200
MAX_BODY = 64 * 1024  # bytes
SORTS = ("newest", "oldest", "alpha", "size")
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self'; "
        "img-src 'self' blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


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
    except (ValueError, TypeError, json.JSONDecodeError):
        return False
    if not isinstance(user, dict) or time.time() - auth_date > max_age:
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


def _bad(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


def _safe_path(raw: str | None) -> str | None:
    """A folder path from the page, or None if it is not a plain path."""
    if not isinstance(raw, str) or len(raw) > 300:
        return None
    parts = [p for p in raw.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return None
    return normalize_path(raw)


def build_web_app(bot, store: Store, username: str,
                  bot_token: str = BOT_TOKEN, owner_id: int = OWNER_ID) -> web.Application:
    @web.middleware
    async def guard(request, handler):
        response = None
        if request.path.startswith("/api/"):
            if not verify_init_data(request.headers.get("X-Init-Data", ""), bot_token, owner_id):
                response = _bad("Not allowed. Reopen the drive from your bot.", 401)
            elif request.method == "POST" and request.content_type != "application/json":
                response = _bad("Send JSON.", 415)
        if response is None:
            response = await handler(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    async def static(request):
        name, ctype = STATIC[request.path]
        return web.Response(body=(HERE / name).read_bytes(), content_type=ctype.split(";")[0],
                            charset="utf-8")

    async def folder(request):
        path = _safe_path(request.query.get("path", "Root"))
        if path is None:
            return _bad("Bad folder.")
        sort = request.query.get("sort", "newest")
        if sort not in SORTS:
            sort = "newest"
        folders = []
        for name in store.list_subfolders(path):
            child = normalize_path(f"{path}/{name}")
            folders.append({"name": name, "path": child, "count": store.tree_file_count(child)})
        files = [_file_json(r) for r in store.list_files(path, sort=sort)]
        return web.json_response({"path": path, "folders": folders, "files": files})

    async def folders(_request):
        return web.json_response({"folders": sorted(store.all_folder_paths())})

    async def search(request):
        q = request.query.get("q", "").strip()[:MAX_QUERY]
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
            return _bad("That file no longer exists.", 404)
        token = store.get_or_create_share_token(mid, LINK_HOURS)
        return web.json_response({"url": f"https://t.me/{username}?start=f_{token}"})

    async def _batch(request) -> tuple[list[int], dict] | web.Response:
        """Read and check the file IDs of a change. Returns (ids, body) or an error response."""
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
            rec = store.get_file(mid)
            if rec is None or rec.get("deleted_at"):
                return _bad("Some files changed. Reopen the drive and try again.", 409)
        return unique, body

    async def move(request):
        checked = await _batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, body = checked
        dest = _safe_path(body.get("dest"))
        if dest is None or not store.folder_exists(dest):
            return _bad("That folder does not exist.", 404)
        return web.json_response({"moved": store.move_files(ids, dest)})

    async def trash(request):
        checked = await _batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, _body = checked
        for mid in ids:
            store.trash_file(mid)
        return web.json_response({"trashed": len(ids)})

    app = web.Application(middlewares=[guard], client_max_size=MAX_BODY)
    for route in STATIC:
        app.router.add_get(route, static)
    app.router.add_get("/api/folder", folder)
    app.router.add_get("/api/folders", folders)
    app.router.add_get("/api/search", search)
    app.router.add_get("/api/thumb/{id:\\d+}", thumb)
    app.router.add_get("/api/open/{id:\\d+}", open_link)
    app.router.add_post("/api/move", move)
    app.router.add_post("/api/trash", trash)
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
    await set_menu_button(application.bot)
    log.info("Mini App listening on port %s", port)


async def set_menu_button(bot, owner_id: int = OWNER_ID) -> None:
    """Show the Drive button only in the owner's chat.

    The default button is reset first, so a button set by an earlier version
    of the bot stops showing for everyone else.
    """
    await bot.set_chat_menu_button(menu_button=MenuButtonDefault())
    public_url = os.environ.get("PUBLIC_URL", "").strip()
    if public_url:
        await bot.set_chat_menu_button(
            chat_id=owner_id,
            menu_button=MenuButtonWebApp(text="Drive", web_app=WebAppInfo(url=public_url)))


async def stop(application) -> None:
    runner = application.bot_data.pop("miniapp_runner", None)
    if runner is not None:
        await runner.cleanup()
