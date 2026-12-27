"""One-shot and resumable uploads."""

from __future__ import annotations

import time
import secrets
import shutil
from aiohttp import web
from telegram.error import RetryAfter, TelegramError
from dbthread import db as _db
from cards import make_preview, needs_preview
from config import ARCHIVE_CHAT_ID
from media import TIMED_TYPES, classify_by_extension, effective_type, probe_duration
from store import now_ist_iso
from uploads import _media_of

from web.common import (
    log,
    MAX_UPLOAD,
    UPLOAD_FORM_ALLOWANCE,
    _file_json,
    _bad,
    _clean_name,
    _safe_path,
    UPLOAD_CHUNK_MAX,
    _session_dir,
    _load_session,
    _received_bytes,
    _new_session,
    _append_chunk,
    _read_capped,
)
from web.context import Context


def register(app: web.Application, ctx: Context) -> None:
    bot, store = ctx.bot, ctx.store

    async def _store_upload(data: bytes, name: str, folder: str, force: bool) -> web.Response:
        """Send one file to the archive group and record it. Used by every upload route."""
        try:
            msg = await bot.send_document(
                chat_id=ARCHIVE_CHAT_ID, document=data, filename=name,
                disable_content_type_detection=True)
        except RetryAfter:
            await _db(store.log_upload, name, folder, len(data), "failed", "Telegram is busy.")
            return _bad("Telegram is busy. Wait a minute and retry.", 429)
        except TelegramError:
            log.warning("upload failed", exc_info=True)
            await _db(store.log_upload, name, folder, len(data), "failed", "Telegram did not accept the file.")
            return _bad("Telegram did not accept the file. Retry.", 502)
        try:
            kind, obj = _media_of(msg)
            dups = await _db(store.find_duplicates, obj.file_unique_id)
            if dups and not force:
                await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=msg.message_id)
                note = f"Already stored as {dups[0]['filename']} in {dups[0]['folder']}."
                await _db(store.log_upload, name, folder, len(data), "duplicate", note)
                return _bad(note, 409)
            thumb_obj = getattr(obj, "thumbnail", None)
            file_type = classify_by_extension(name)
            rec = {
                "message_id": msg.message_id, "filename": name, "folder": folder,
                "type": file_type, "stored_at": now_ist_iso(), "file_size": len(data),
                "duration": getattr(obj, "duration", None),
                "thumb_file_id": thumb_obj.file_id if thumb_obj else None,
                "file_unique_id": obj.file_unique_id,
                "send_file_id": obj.file_id, "send_kind": kind,
            }
            # Telegram reports no length for a file sent as a document.
            if rec["duration"] is None and effective_type(rec) in TIMED_TYPES:
                rec["duration"] = await probe_duration(data)
            await _db(store.add_file, rec)
        except Exception:
            log.exception("could not record an upload")
            await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=msg.message_id)
            await _db(store.log_upload, name, folder, len(data), "failed", "Could not save the file.")
            return _bad("Could not save the file. Retry.", 500)
        await _db(store.log_upload, name, folder, len(data), "stored", None, msg.message_id)
        if needs_preview(rec):
            try:
                await make_preview(bot, rec, obj.file_id)
            except Exception:
                log.warning("no preview for %s", msg.message_id)
        return web.json_response({"file": _file_json(rec)})

    async def upload(request):
        """One-shot multipart upload, kept for older pages. The current page uses the resumable routes."""
        folder = _safe_path(request.query.get("folder", "Root"))
        if folder is None or not await _db(store.folder_exists, folder):
            return _bad("That folder does not exist.", 404)
        # Refuse oversized requests from the header, before any of the body is read into memory.
        if request.content_length and request.content_length > MAX_UPLOAD + UPLOAD_FORM_ALLOWANCE:
            return _bad("Files over 50 MB must be sent in the chat.", 413)
        part = await (await request.multipart()).next()
        name = _clean_name(getattr(part, "filename", None))
        if name is None:
            return _bad("That file name cannot be used.")
        data = bytearray()
        while chunk := await part.read_chunk():
            data += chunk
            if len(data) > MAX_UPLOAD:
                return _bad("Files over 50 MB must be sent in the chat.", 413)
        if not data:
            return _bad("That file is empty.")
        return await _store_upload(bytes(data), name, folder, request.query.get("force") == "1")

    async def upload_start(request):
        """Open a resumable upload. The bytes follow in chunks, so the page can pause and resume."""
        try:
            body = await request.json()
        except ValueError:
            return _bad("Bad request.")
        if not isinstance(body, dict):
            return _bad("Bad request.")
        name = _clean_name(body.get("name"))
        folder = _safe_path(body.get("folder", "Root"))
        size = body.get("size")
        if name is None:
            return _bad("That file name cannot be used.")
        if folder is None or not await _db(store.folder_exists, folder):
            return _bad("That folder does not exist.", 404)
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            return _bad("Bad request.")
        if size == 0:
            return _bad("That file is empty.")
        if size > MAX_UPLOAD:
            return _bad("Files over 50 MB must be sent in the chat.", 413)
        sid = secrets.token_hex(12)
        await _db(_new_session, sid, {"name": name, "folder": folder, "size": size, "created": time.time()})
        return web.json_response({"id": sid, "received": 0, "size": size})

    async def upload_status(request):
        found = await _db(_load_session, request.match_info["id"])
        if found is None:
            return _bad("That upload has ended.", 404)
        _dir, meta = found
        received = await _db(_received_bytes, request.match_info["id"])
        return web.json_response({"received": received, "size": meta["size"], "name": meta["name"]})

    async def upload_chunk(request):
        sid = request.match_info["id"]
        try:
            offset = int(request.query.get("offset", ""))
        except ValueError:
            return _bad("Bad request.")
        if await _db(_load_session, sid) is None:
            return _bad("That upload has ended.", 404)
        body = await _read_capped(request.content, UPLOAD_CHUNK_MAX)
        if body is None:
            return _bad("Chunks are at most 4 MB.", 413)
        state, value = await _db(_append_chunk, sid, offset, body)
        if state == "gone":
            return _bad("That upload has ended.", 404)
        if state == "conflict":
            return web.json_response(
                {"error": "The upload moved on. Resume from the received position.", "received": value}, status=409)
        if state == "too big":
            return _bad("That is more than the file was declared to be.", 400)
        return web.json_response({"received": value})

    async def upload_finish(request):
        sid = request.match_info["id"]
        found = await _db(_load_session, sid)
        if found is None:
            return _bad("That upload has ended.", 404)
        session_dir, meta = found
        received = await _db(_received_bytes, sid)
        if received != meta["size"]:
            return web.json_response(
                {"error": "The upload is not complete yet.", "received": received}, status=409)
        if not await _db(store.folder_exists, meta["folder"]):
            return _bad("That folder does not exist.", 404)
        data = await _db((session_dir / "data.bin").read_bytes)
        # The session is kept unless the file is stored, so a duplicate can be retried with force.
        response = await _store_upload(data, meta["name"], meta["folder"], request.query.get("force") == "1")
        if response.status == 200:
            await _db(shutil.rmtree, session_dir, True)
        return response

    async def upload_cancel(request):
        session_dir = _session_dir(request.match_info["id"])
        if session_dir is not None:
            await _db(shutil.rmtree, session_dir, True)
        return web.json_response({"ok": True})

    async def upload_log_view(_request):
        return web.json_response({"uploads": await _db(store.upload_log, 100)})

    app.router.add_post("/api/upload", upload)
    app.router.add_post("/api/upload/start", upload_start)
    app.router.add_get("/api/upload/{id}", upload_status)
    app.router.add_delete("/api/upload/{id}", upload_cancel)
    app.router.add_post("/api/upload/{id}/chunk", upload_chunk)
    app.router.add_post("/api/upload/{id}/finish", upload_finish)
    app.router.add_get("/api/upload-log", upload_log_view)
