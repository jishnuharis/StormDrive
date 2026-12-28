"""Previews and video playback."""

from __future__ import annotations

import asyncio
import mimetypes
import secrets
from pathlib import Path
from urllib.parse import quote
from aiohttp import web
import mtproto

from web.common import (
    log,
    BOT_DOWNLOAD_LIMIT,
    PLAY_LIMIT,
    STREAM_TTL,
    stream_cookie,
    VIDEO_CACHE,
    _bad,
    _matches_filter,
    make_stream_token,
    check_stream_token,
    _cache_file,
    _trim_cache,
    parse_range,
    SECURITY_HEADERS,
)
from web.context import Context


def register(app: web.Application, ctx: Context) -> None:
    bot = ctx.bot
    bot_token = ctx.bot_token

    async def _fetch_to_cache(rec: dict, path: Path) -> bool:
        """Download a small video from the Bot API into the cache. False if that fails."""
        part = path.with_suffix(".part")
        try:
            tg_file = await bot.get_file(rec["send_file_id"])
            data = bytes(await tg_file.download_as_bytearray())
            VIDEO_CACHE.mkdir(parents=True, exist_ok=True)
            part.write_bytes(data)
        except Exception:
            part.unlink(missing_ok=True)
            log.warning("could not download video %s", rec["message_id"], exc_info=True)
            return False
        part.replace(path)
        _trim_cache()
        return True

    async def _fetch_via_mtproto(rec: dict, path: Path) -> bool:
        """Fetch a larger video through MTProto into the cache. False if that fails."""
        part = path.with_suffix(".part")
        try:
            VIDEO_CACHE.mkdir(parents=True, exist_ok=True)
            ok = await mtproto.download(rec["message_id"], part, whole=True)
        except Exception:
            ok = False
        if not ok:
            part.unlink(missing_ok=True)
            return False
        part.replace(path)
        _trim_cache()
        return True

    async def _download_large(rec: dict) -> bytes:
        """A picture over 20 MB, fetched whole over MTProto."""
        VIDEO_CACHE.mkdir(parents=True, exist_ok=True)
        part = VIDEO_CACHE / f"preview-{rec['message_id']}-{secrets.token_hex(4)}.part"
        try:
            if not await mtproto.download(rec["message_id"], part, whole=True):
                raise OSError("too large or missing")
            return await asyncio.to_thread(part.read_bytes)
        finally:
            part.unlink(missing_ok=True)

    async def _download(file_id: str) -> bytes:
        tg_file = await bot.get_file(file_id)
        return bytes(await tg_file.download_as_bytearray())

    async def _stream_direct(request, rec: dict, headers: dict) -> web.StreamResponse:
        """Serve a file too large to cache, reading just the requested range from Telegram."""
        mid = rec["message_id"]
        try:
            size = await mtproto.size_of(mid)
        except Exception:
            log.warning("could not read %s", mid, exc_info=True)
            return _bad("Could not load the file. Try again.", 502)
        if not size:
            return _bad("That file is no longer in the archive.", 404)
        try:
            wanted = parse_range(request.headers.get("Range"), size)
        except ValueError:
            return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
        start, end = wanted or (0, size - 1)
        response = web.StreamResponse(status=206 if wanted else 200, headers=headers)
        response.content_length = end - start + 1
        if wanted:
            response.headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        await response.prepare(request)
        try:
            async for chunk in mtproto.iter_bytes(mid, start, end):
                await response.write(chunk)
            await response.write_eof()
        except ConnectionError:
            pass  # the player moved on or was closed
        return response

    async def preview(request):
        rec = await ctx.live_file(int(request.match_info["id"]))
        if rec is None or rec.get("send_kind") not in ("photo", "document"):
            return _bad("No preview for this file.", 404)
        mime = "image/jpeg" if rec["send_kind"] == "photo" else mimetypes.guess_type(rec["filename"])[0]
        if not mime or not mime.startswith("image/"):
            return _bad("No preview for this file.", 415)
        large = (rec.get("file_size") or 0) > BOT_DOWNLOAD_LIMIT
        if not rec.get("send_file_id") or (large and not mtproto.enabled()):
            return _bad("Too large to preview here. Open it in the chat.", 413)
        try:
            data = await (_download_large(rec) if large else _download(rec["send_file_id"]))
        except Exception:
            return _bad("Could not load the preview. Try again.", 502)
        return web.Response(body=data, content_type=mime, headers={"Cache-Control": "private, max-age=600"})

    async def stream_token(request):
        body = await ctx.json(request)
        mid = body.get("id") if body else None
        rec = await ctx.live_file(mid) if isinstance(mid, int) and not isinstance(mid, bool) else None
        if rec is None or (not body.get("download") and not (_matches_filter(rec.get("type"), "video") or _matches_filter(rec.get("type"), "audio"))):
            return _bad("That video no longer exists.", 404)
        # The token travels in an HttpOnly cookie scoped to this file, not in the URL,
        # so it stays out of logs, referrers and history.
        token = make_stream_token(mid, bot_token)
        reply = web.json_response({"url": f"/stream/{mid}" + ("?dl=1" if body.get("download") else "")})
        reply.set_cookie(stream_cookie(mid), token, max_age=STREAM_TTL, path=f"/stream/{mid}",
                         secure=True, httponly=True, samesite="Strict")
        return reply

    async def stream(request):
        mid = int(request.match_info["id"])
        if not check_stream_token(mid, request.cookies.get(stream_cookie(mid), ""), bot_token):
            return _bad("This play link has expired. Tap Play again.", 403)
        rec = await ctx.live_file(mid)
        download = request.query.get("dl") == "1"
        if rec is None or (not download and not (_matches_filter(rec.get("type"), "video") or _matches_filter(rec.get("type"), "audio"))):
            return _bad("That video no longer exists.", 404)
        size = rec.get("file_size")
        if not size:
            return _bad("This video cannot be played here.", 404)
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
        path = _cache_file(mid)
        headers["Content-Type"] = mimetypes.guess_type(rec["filename"])[0] or "application/octet-stream"
        if download:
            # Only PDFs open in place. Anything else (HTML, SVG) must never render on this origin.
            how = "inline" if headers["Content-Type"] == "application/pdf" else "attachment"
            headers["Content-Disposition"] = f"{how}; filename*=UTF-8''{quote(rec['filename'])}"
        if not path.exists():
            if size <= BOT_DOWNLOAD_LIMIT and rec.get("send_file_id"):
                ok = await _fetch_to_cache(rec, path)
            elif size <= PLAY_LIMIT and mtproto.enabled():
                ok = await _fetch_via_mtproto(rec, path)
            elif mtproto.enabled():
                return await _stream_direct(request, rec, headers)
            else:
                return _bad("This video is too large to play here. Open it in the chat.", 413)
            if not ok:
                return _bad("Could not load the video. Try again.", 502)
        # FileResponse serves byte ranges, so seeking reads from the cached copy only.
        return web.FileResponse(path, headers=headers)

    app.router.add_get("/api/preview/{id:\\d+}", preview)
    app.router.add_post("/api/stream-token", stream_token)
    app.router.add_get("/stream/{id:\\d+}", stream)
