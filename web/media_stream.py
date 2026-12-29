"""Previews and video playback."""

from __future__ import annotations

import asyncio
import mimetypes
import secrets
import re
from pathlib import Path
from urllib.parse import quote
from aiohttp import web
import mtproto
import parts
import zipstream

from config import DATA_DIR
from media import download_name
from web.common import (
    log,
    BOT_DOWNLOAD_LIMIT,
    PLAY_LIMIT,
    STREAM_TTL,
    stream_cookie,
    VIDEO_CACHE,
    _bad,
    _matches_filter,
    _cache_file,
    _trim_cache,
    parse_range,
    SECURITY_HEADERS,
)
from web.context import Context
from web.grants import DOWNLOAD_TTL, Grants

# Link previewers must not use up a one-time code.
PREVIEWERS = re.compile(r"TelegramBot|Googlebot|bingbot|Twitterbot|Slackbot|Discordbot|"
                        r"facebookexternalhit|WhatsApp|SkypeUriPreview|crawler|spider", re.I)
ZIP_FILES = 2000  # no size limit: the ZIP is streamed, nothing is kept on disk
OFFLINE_MAX = 500 * 1000 * 1000
USED_LINK = "This download link was already used, expired or cancelled. Tap Download again."


def _playable(rec: dict) -> bool:
    return _matches_filter(rec.get("type"), "video") or _matches_filter(rec.get("type"), "audio")


class _Crcs(dict):
    """CRCs already worked out, written through to disk so a restart keeps them."""

    def __init__(self, grants: Grants, found: dict):
        super().__init__(found)
        self._grants = grants

    def __setitem__(self, mid: int, crc: int) -> None:
        super().__setitem__(mid, crc)
        self._grants.save_crc(mid, crc)


def register(app: web.Application, ctx: Context) -> None:
    bot = ctx.bot
    grants = Grants(DATA_DIR / "grants.db")
    active: set = set()  # connections that are sending a file right now
    cancelled = 0  # goes up each time everything is cancelled
    alerts: set[asyncio.Task] = set()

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

    async def _send(request, headers: dict, size: int, etag: str, chunks, epoch: int) -> web.StreamResponse:
        """Send a file, or one byte range of it, so that cancelling can cut it off."""
        headers = {**headers, "ETag": etag}
        wanted = None
        if request.headers.get("If-Range", etag) == etag:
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
        transport = request.transport
        active.add(transport)
        try:
            await response.prepare(request)
            # Cancelled while the file was still being fetched: send nothing.
            if epoch != cancelled:
                transport.abort()
            elif request.method != "HEAD":
                async for chunk in chunks(start, end):
                    await response.write(chunk)
                await response.write_eof()
        except ConnectionError:
            pass  # the player moved on, was closed, or the transfer was cancelled
        except Exception:
            log.warning("a transfer failed part way", exc_info=True)
            transport.abort()  # so the browser reports a failure, not a short file
        finally:
            active.discard(transport)
        return response

    async def _read_file(path: Path, start: int, end: int):
        with path.open("rb") as handle:
            handle.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = await asyncio.to_thread(handle.read, min(left, 256 * 1024))
                if not chunk:
                    return
                left -= len(chunk)
                yield chunk

    async def _stream_direct(request, rec: dict, headers: dict, epoch: int) -> web.StreamResponse:
        """Serve a file too large to cache, reading just the requested range from Telegram."""
        mid = rec["message_id"]
        try:
            size = await mtproto.size_of(mid)
        except Exception:
            log.warning("could not read %s", mid, exc_info=True)
            return _bad("Could not load the file. Try again.", 502)
        if not size:
            return _bad("That file is no longer in the archive.", 404)
        return await _send(request, headers, size, f'"{mid}-{size}"',
                           lambda start, end: mtproto.iter_bytes(mid, start, end), epoch)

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

    async def _alert(rec: dict) -> None:
        try:
            await bot.send_message(
                chat_id=ctx.owner_id,
                text=f"⚠️ A download link was opened for: {rec['filename']}\n"
                     "Not you? Open StormDrive > Settings > Cancel all downloads.")
        except Exception:
            log.warning("could not send the download alert", exc_info=True)

    async def stream_token(request):
        body = await ctx.json(request)
        mid = body.get("id") if body else None
        rec = await ctx.live_file(mid) if isinstance(mid, int) and not isinstance(mid, bool) else None
        if rec is None:
            return _bad("That file no longer exists.", 404)
        if body.get("download"):
            size = rec.get("file_size")
            if not size or (size > PLAY_LIMIT and not mtproto.enabled()):
                return _bad("This file is too large to download here. Open it in the chat.", 413)
            return web.json_response({"url": f"/download/{mid}?code={grants.new_code(mid)}"})
        if not (_playable(rec) or rec["filename"].lower().endswith(".pdf")):
            return _bad("That video no longer exists.", 404)
        reply = web.json_response({"url": f"/stream/{mid}"})
        reply.set_cookie(stream_cookie(mid), grants.view(mid), max_age=STREAM_TTL, path=f"/stream/{mid}",
                         secure=True, httponly=True, samesite="Strict")
        return reply

    async def offline_copy(request):
        """A favourite's bytes, for the app to keep on the device. The sign-in data is checked by the guard."""
        epoch = cancelled
        rec = await ctx.live_file(int(request.match_info["id"]))
        if rec is None:
            return _bad("That file no longer exists.", 404)
        if not rec.get("favourite"):
            return _bad("Only favourites can be kept offline.", 403)
        size = rec.get("file_size")
        if not size or size > OFFLINE_MAX or (size > BOT_DOWNLOAD_LIMIT and not mtproto.enabled()):
            return _bad("This file is too large to keep offline.", 413)
        return await _serve(request, rec, True, epoch)

    async def download(request):
        return await _guarded(request, int(request.match_info["id"]), "download")

    async def download_zip(request):
        return await _guarded(request, -int(request.match_info["id"]), "zip")

    async def _guarded(request, mid: int, route: str):
        """One-time code first, then the browser-bound cookie."""
        agent = request.headers.get("User-Agent", "")
        name, url = f"sd_dl_{abs(mid)}", f"/{route}/{abs(mid)}"
        epoch = cancelled
        code = request.query.get("code")
        if code is None:
            if not grants.check(mid, "download", request.cookies.get(name, ""), agent):
                return _bad(USED_LINK, 403)
            if route == "zip":
                return await _serve_zip(request, mid, epoch)
            rec = await ctx.live_file(mid)
            if rec is None:
                return _bad("That file no longer exists.", 404)
            return await _serve(request, rec, True, epoch)
        if PREVIEWERS.search(agent):
            return _bad(USED_LINK, 403)
        token = grants.redeem(mid, code, agent)
        if token is None:
            return _bad(USED_LINK, 403)
        rec = ({"filename": f"ZIP of {len(grants.zip_ids(mid))} files"} if route == "zip"
               else await ctx.live_file(mid))
        if rec is None:
            return _bad("That file no longer exists.", 404)
        task = asyncio.create_task(_alert(rec))
        alerts.add(task)
        task.add_done_callback(alerts.discard)
        # Lax, not Strict: the link is opened from Telegram, which counts as another site.
        reply = web.Response(status=303, headers={"Location": url})
        reply.set_cookie(name, token, max_age=DOWNLOAD_TTL, path=url,
                         secure=True, httponly=True, samesite="Lax")
        return reply

    async def zip_token(request):
        body = await ctx.json(request) or {}
        folder, ids = body.get("folder"), body.get("ids")
        folders = [folder] if isinstance(folder, str) else body.get("folders")
        folders = [f for f in folders if isinstance(f, str) and f] if isinstance(folders, list) else []
        records = [r for r in ctx.store.all_files() if not r.get("deleted_at")]
        wanted = {i for i in ids if isinstance(i, int)} if isinstance(ids, list) else set()
        records = [r for r in records if r["message_id"] in wanted
                   or any(r["folder"] == f or r["folder"].startswith(f + "/") for f in folders)]
        if not records:
            return _bad("There is nothing to zip.", 404)
        sizes = [r.get("file_size") for r in records]
        if len(records) > ZIP_FILES or not all(sizes):
            return _bad(f"A ZIP can hold {ZIP_FILES} files at most.", 413)
        if not mtproto.enabled() and max(sizes) > BOT_DOWNLOAD_LIMIT:
            return _bad("Files over 20 MB need API_ID and API_HASH to go in a ZIP.", 413)
        key = secrets.randbelow(2**31) + 1
        grants.save_zip(-key, [r["message_id"] for r in records])
        return web.json_response({"url": f"/zip/{key}?code={grants.new_code(-key)}"})

    async def _serve_zip(request, key: int, epoch: int):
        records = [await ctx.live_file(mid) for mid in grants.zip_ids(key)]
        if not records or not all(records):
            return _bad("Some of those files are gone. Make the ZIP again.", 404)
        entries, used = [], set()
        for rec in records:
            name = download_name(rec).replace("/", "_").replace("\\", "_")
            parent = rec["folder"].removeprefix("Root").strip("/")
            arc = f"{parent}/{name}" if parent else name
            if arc.lower() in used:
                arc = f"{parent}/{rec['message_id']}_{name}".lstrip("/")
            used.add(arc.lower())
            entries.append((arc, rec["file_size"], rec["message_id"]))
        by_id = {r["message_id"]: r for r in records}
        headers = {"Content-Type": "application/zip", "Cache-Control": "private, no-store",
                   "Accept-Ranges": "bytes", "Content-Disposition": 'attachment; filename="stormdrive.zip"'}
        crcs = _Crcs(grants, grants.crcs([e[2] for e in entries]))
        return await _send(request, headers, zipstream.total_size(entries), f'"zip{-key}"',
                           lambda start, end: zipstream.stream(
                               entries, lambda mid: _file_chunks(by_id[mid]), crcs, start, end), epoch)

    async def _file_chunks(rec: dict):
        mid, size = rec["message_id"], rec["file_size"]
        if ctx.store.get_parts(mid):
            source = parts.iter_file(ctx.store, mid, 0, size - 1)
        elif mtproto.enabled():
            source = mtproto.iter_bytes(mid, 0, size - 1)
        else:
            yield await _download(rec["send_file_id"])
            return
        async for chunk in source:
            yield chunk

    async def cancel_downloads(_request):
        nonlocal cancelled
        cancelled += 1
        grants.cancel_all()
        for transport in list(active):
            transport.abort()  # cuts off transfers already running
        return web.json_response({"ok": True})

    async def stream(request):
        mid = int(request.match_info["id"])
        epoch = cancelled
        if not grants.check(mid, "view", request.cookies.get(stream_cookie(mid), "")):
            return _bad("This play link has expired. Tap Play again.", 403)
        rec = await ctx.live_file(mid)
        if rec is None or not (_playable(rec) or rec["filename"].lower().endswith(".pdf")):
            return _bad("That video no longer exists.", 404)
        return await _serve(request, rec, False, epoch)

    async def _serve(request, rec: dict, download: bool, epoch: int) -> web.StreamResponse:
        mid = rec["message_id"]
        size = rec.get("file_size")
        if not size:
            return _bad("This video cannot be played here.", 404)
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
        if ctx.store.get_parts(mid):
            if not mtproto.enabled():
                return _bad("Large files need API_ID and API_HASH.", 413)
            headers["Content-Type"] = mimetypes.guess_type(rec["filename"])[0] or "application/octet-stream"
            if download or headers["Content-Type"] == "application/pdf":
                how = "inline" if headers["Content-Type"] == "application/pdf" else "attachment"
                headers["Content-Disposition"] = f"{how}; filename*=UTF-8''{quote(download_name(rec))}"
            return await _send(request, headers, size, f'"{mid}-{size}"',
                               lambda start, end: parts.iter_file(ctx.store, mid, start, end), epoch)
        path = _cache_file(mid)
        headers["Content-Type"] = mimetypes.guess_type(rec["filename"])[0] or "application/octet-stream"
        if download or headers["Content-Type"] == "application/pdf":
            # Only PDFs open in place. Anything else (HTML, SVG) must never render on this origin.
            how = "inline" if headers["Content-Type"] == "application/pdf" else "attachment"
            headers["Content-Disposition"] = f"{how}; filename*=UTF-8''{quote(download_name(rec))}"
        if not path.exists():
            if size <= BOT_DOWNLOAD_LIMIT and rec.get("send_file_id"):
                ok = await _fetch_to_cache(rec, path)
            elif size <= PLAY_LIMIT and mtproto.enabled():
                ok = await _fetch_via_mtproto(rec, path)
            elif mtproto.enabled():
                return await _stream_direct(request, rec, headers, epoch)
            else:
                return _bad("This video is too large to play here. Open it in the chat.", 413)
            if not ok:
                return _bad("Could not load the video. Try again.", 502)
        # Ranges are read from the cached copy, so seeking does not go back to Telegram.
        size = path.stat().st_size
        return await _send(request, headers, size, f'"{mid}-{size}"',
                           lambda start, end: _read_file(path, start, end), epoch)

    app.router.add_get("/api/preview/{id:\\d+}", preview)
    app.router.add_post("/api/stream-token", stream_token)
    app.router.add_get("/api/offline/{id:\\d+}", offline_copy, allow_head=False)
    app.router.add_get("/stream/{id:\\d+}", stream)
    app.router.add_get("/download/{id:\\d+}", download, allow_head=False)
    app.router.add_post("/api/downloads/cancel", cancel_downloads)
    app.router.add_post("/api/zip-token", zip_token)
    app.router.add_get("/zip/{id:\\d+}", download_zip, allow_head=False)
