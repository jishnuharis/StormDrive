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
- Deleting moves files to Trash; only files already in Trash can be deleted for good.

Files are opened the same way as share links: the page asks the bot for a
short-lived link, and the bot sends the file when it is opened.
"""

from __future__ import annotations

import html
import os
from aiohttp import web
from aiohttp.abc import AbstractAccessLogger
from telegram import MenuButtonDefault, MenuButtonWebApp, WebAppInfo
from config import BOT_TOKEN, OWNER_ID
from store import Store

from web import browse, files, folders, media_stream, shares, uploads
from web.common import (
    log,
    HERE,
    STATIC,
    STREAM_TTL,
    MAX_BODY,
    SECURITY_HEADERS,
    RateLimiter,
    verify_init_data,
    _bad,
    parse_range,
    READ_PER_MINUTE,
    WRITE_PER_MINUTE,
)
from web.context import Context

__all__ = ["RateLimiter", "build_web_app", "parse_range",
           "set_menu_button", "start", "stop", "verify_init_data", "STREAM_TTL"]



class PathLogger(AbstractAccessLogger):
    """Logs the path without the query string, so download codes stay out of the log."""

    def log(self, request, response, time):
        self.logger.info("%s %s %s %.2fs", request.method, request.path, response.status, time)


def build_web_app(bot, store: Store, username: str,
                  bot_token: str = BOT_TOKEN, owner_id: int = OWNER_ID,
                  read_per_minute: int = READ_PER_MINUTE,
                  write_per_minute: int = WRITE_PER_MINUTE) -> web.Application:
    reads = RateLimiter(read_per_minute)
    writes = RateLimiter(write_per_minute)

    def expected_type(path: str) -> str:
        if path == "/api/upload":
            return "multipart/form-data"
        return "application/octet-stream" if is_chunk(path) else "application/json"

    def is_chunk(path: str) -> bool:
        return path.startswith("/api/upload/") and path.endswith("/chunk")

    @web.middleware
    async def guard(request, handler):
        response = None
        # Play links carry their own short-lived token and are not counted: seeking sends many requests.
        if request.path.startswith("/api/"):
            if not verify_init_data(request.headers.get("X-Init-Data", ""), bot_token, owner_id):
                response = _bad("Not allowed. Reopen the drive from your bot.", 401)
            elif request.method == "POST" and request.content_type != expected_type(request.path):
                response = _bad("Send JSON.", 415)
            # Chunks are capped by size and by the session's declared length, so they do not use the write budget.
            elif request.method == "POST" and not is_chunk(request.path) and not writes.allow():
                response = _bad("Too many changes. Wait a minute and try again.", 429)
            elif request.method != "POST" and not reads.allow():
                response = _bad("Too many requests. Wait a minute and try again.", 429)
        if response is None:
            response = await handler(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    async def static(request):
        name, ctype = STATIC[request.path]
        source = HERE / name
        if source.is_dir():  # the script is kept in parts, joined in name order
            body = b"".join(part.read_bytes() for part in sorted(source.glob("*.js")))
        else:
            body = source.read_bytes()
        if name.endswith(".html"):  # link previews need a full address for the picture
            public = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
            body = body.replace(b"__PUBLIC_URL__", html.escape(public).encode())
        response = web.Response(body=body, content_type=ctype.split(";")[0],
                                charset="utf-8" if ctype.startswith("text/") else None)
        if name == "sw.js":  # the worker also keeps Telegram's script, so it must be able to fetch it
            response.headers["Content-Security-Policy"] = SECURITY_HEADERS["Content-Security-Policy"].replace(
                "connect-src 'self'", "connect-src 'self' https://telegram.org")
        return response

    app = web.Application(middlewares=[guard], client_max_size=MAX_BODY)
    for route in STATIC:
        app.router.add_get(route, static)
    ctx = Context(bot, store, username, bot_token, owner_id)
    browse.register(app, ctx)
    files.register(app, ctx)
    folders.register(app, ctx)
    media_stream.register(app, ctx)
    shares.register(app, ctx)
    uploads.register(app, ctx)
    return app


async def start(application) -> None:
    """Start the web server beside the bot. Does nothing unless Railway sets PORT."""
    port = int(os.environ.get("PORT", "0") or 0)
    if not port:
        log.info("Mini App is off: PORT is not set")
        return
    me = await application.bot.get_me()
    web_app = build_web_app(application.bot, application.bot_data["store"], me.username)
    runner = web.AppRunner(web_app, access_log_class=PathLogger)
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
