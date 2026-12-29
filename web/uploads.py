"""One-shot and resumable uploads."""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import time
from types import SimpleNamespace
from aiohttp import web
import fetchurl
import mtproto
from telegram.error import RetryAfter, TelegramError
from dbthread import db as _db
from cards import make_preview, needs_preview
from config import ARCHIVE_CHAT_ID
from media import TIMED_TYPES, classify_by_extension, effective_type, probe_duration
from uploads import _media_of, build_record
from media import detect_mime, mime_extension

from web.common import (
    log,
    MAX_UPLOAD,
    SESSIONS_DIR,
    SESSION_TTL,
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

PART_BYTES = 1900 * 1024 * 1024  # a longer file is stored as several messages


def _save_meta(folder, meta: dict) -> None:
    temp = folder / "meta.tmp"
    temp.write_text(json.dumps(meta), encoding="utf-8")
    temp.replace(folder / "meta.json")


def register(app: web.Application, ctx: Context) -> None:
    bot, store = ctx.bot, ctx.store

    async def _send(source, name: str):
        """Send bytes through the Bot API, or look up a relayed message that is already in the group."""
        if isinstance(source, bytes):
            return await bot.send_document(
                chat_id=ARCHIVE_CHAT_ID, document=source, filename=name,
                disable_content_type_detection=True)
        mid = source
        # Forwarding returns the Bot API's view of the message, with the file IDs the drive needs.
        try:
            copy = await bot.forward_message(
                chat_id=ARCHIVE_CHAT_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid,
                disable_notification=True)
        except Exception:
            log.warning("could not read back message %s", mid)
            raise
        try:
            await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=copy.message_id)
        except TelegramError:
            log.warning("could not remove the temporary copy %s", copy.message_id)
        # The same message under its original ID.
        kinds = ("document", "video", "audio", "voice", "sticker", "photo")
        return SimpleNamespace(message_id=mid, **{kind: getattr(copy, kind, None) for kind in kinds})

    async def _store_upload(source, name: str, folder: str, force: bool, size: int = 0) -> web.Response:
        """Send one file (bytes, or a path on disk) to the archive group and record it."""
        relayed = isinstance(source, int)
        size = size if relayed else len(source)
        try:
            msg = await _send(source, name)
        except RetryAfter:
            await _db(store.log_upload, name, folder, size, "failed", "Telegram is busy.")
            return _bad("Telegram is busy. Wait a minute and retry.", 429)
        except Exception:
            log.warning("upload failed", exc_info=True)
            await _db(store.log_upload, name, folder, size, "failed", "Telegram did not accept the file.")
            return _bad("Telegram did not accept the file. Retry.", 502)
        try:
            kind, obj = _media_of(msg)
            dups = await _db(store.find_duplicates, obj.file_unique_id)
            if dups and not force:
                if not relayed:  # a relayed message is kept, so "upload anyway" can use it
                    await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=msg.message_id)
                note = f"Already stored as {dups[0]['filename']} in {dups[0]['folder']}."
                await _db(store.log_upload, name, folder, size, "duplicate", note)
                return _bad(note, 409)
            rec = build_record(msg.message_id, name, folder, classify_by_extension(name), kind, obj, size)
            if not rec["extension"] and not relayed:
                rec["extension"] = mime_extension(detect_mime(source[:8192])) or None
            # Telegram reports no length for a file sent as a document.
            if isinstance(source, bytes) and rec["duration"] is None and effective_type(rec) in TIMED_TYPES:
                rec["duration"] = await probe_duration(source)
            await _db(store.add_file, rec)
        except Exception:
            log.exception("could not record an upload")
            await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=msg.message_id)
            await _db(store.log_upload, name, folder, size, "failed", "Could not save the file.")
            return _bad("Could not save the file. Retry.", 500)
        await _db(store.log_upload, name, folder, size, "stored", None, msg.message_id)
        if needs_preview(rec):
            try:
                await make_preview(bot, rec, obj.file_id, store)
            except Exception:
                log.warning("no preview for %s", msg.message_id)
        return web.json_response({"file": _file_json(rec)})

    # Large files take longer to send than a request may stay open, so they are sent in the background.
    sending: dict[str, asyncio.Task] = {}

    async def _send_session(session_dir, meta: dict, force: bool) -> web.Response:
        source = await _db((session_dir / "data.bin").read_bytes)
        # The session is kept unless the file is stored, so a duplicate can be retried with force.
        response = await _store_upload(source, meta["name"], meta["folder"], force)
        if response.status == 200:
            await _db(shutil.rmtree, session_dir, True)
        return response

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
        relay = size > MAX_UPLOAD
        if relay and not mtproto.enabled():
            return _bad("Files over 50 MB must be sent in the chat.", 413)
        await _sweep_relays()
        sid = secrets.token_hex(12)
        meta = {"name": name, "folder": folder, "size": size, "created": time.time()}
        if relay:
            meta.update(relay=True, received=0, sent=[])
        await _db(_new_session, sid, meta)
        return web.json_response({"id": sid, "received": 0, "size": size})

    locks: dict[str, asyncio.Lock] = {}

    async def _drop_sent(meta: dict) -> None:
        for mid, _size in meta.get("sent", []):
            try:
                await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except TelegramError:
                log.warning("could not delete part %s", mid)

    async def _sweep_relays() -> None:
        """Delete the Telegram messages of relayed uploads nobody came back to."""
        if not SESSIONS_DIR.exists():
            return
        for folder in list(SESSIONS_DIR.iterdir()):
            found = await _db(_load_session, folder.name)
            if found and found[1].get("relay") and found[1]["created"] < time.time() - SESSION_TTL:
                await _drop_sent(found[1])
                await _db(shutil.rmtree, folder, True)

    async def _relay_chunk(sid: str, offset: int, body: bytes) -> web.Response:
        async with locks.setdefault(sid, asyncio.Lock()):
            found = await _db(_load_session, sid)
            if found is None:
                return _bad("That upload has ended.", 404)
            session_dir, meta = found
            size, have = meta["size"], meta["received"]
            if offset != have:
                return web.json_response(
                    {"error": "The upload moved on. Resume from the received position.", "received": have}, status=409)
            end = offset + len(body)
            if end > size:
                return _bad("That is more than the file was declared to be.")
            if end != size and len(body) % mtproto.PIECE:
                return _bad("Bad chunk size.")
            start = offset
            try:
                at = 0
                while at < len(body):  # once per Telegram message this chunk touches
                    pos = offset + at
                    number = pos // PART_BYTES
                    start = number * PART_BYTES
                    length = min(PART_BYTES, size - start)
                    total = -(-length // mtproto.PIECE)
                    first = (pos - start) // mtproto.PIECE
                    take = min(len(body) - at, start + length - pos)
                    big = length > mtproto.SMALL
                    if first == 0:
                        meta["tg_id"] = mtproto.new_file_id()
                    pieces = [body[p:p + mtproto.PIECE] for p in range(at, at + take, mtproto.PIECE)]
                    saves = [asyncio.create_task(mtproto.save_part(meta["tg_id"], first + n, total, piece, big))
                             for n, piece in enumerate(pieces)]
                    try:
                        await asyncio.gather(*saves)
                    finally:
                        for task in saves:
                            task.cancel()  # does nothing to the ones that finished
                    at += take
                    if first + len(pieces) == total:
                        name = meta["name"] if size <= PART_BYTES else f"{meta['name'][:180]}.part{number + 1}"
                        try:
                            mid = await mtproto.send_parts(meta["tg_id"], total, name, big)
                        except Exception:
                            meta["received"] = start  # Telegram may have dropped the pieces: send them again
                            await _db(_save_meta, session_dir, meta)
                            raise
                        meta["sent"].append([mid, length])
                        meta["received"] = start + length
                        await _db(_save_meta, session_dir, meta)
            except Exception:
                log.warning("relaying an upload failed", exc_info=True)
                return _bad("Telegram did not accept the data. Retry to resume.", 502)
            meta["received"], meta["created"] = end, time.time()
            await _db(_save_meta, session_dir, meta)
            return web.json_response({"received": end})

    async def _finish_relay(sid: str, session_dir, meta: dict, force: bool) -> web.Response:
        async with locks.setdefault(sid, asyncio.Lock()):
            if not session_dir.exists():
                return _bad("That upload has ended.", 404)
            sent, name, folder, size = meta["sent"], meta["name"], meta["folder"], meta["size"]
            if len(sent) == 1:
                response = await _store_upload(sent[0][0], name, folder, force, size)
                if response.status not in (200, 409):
                    meta.update(received=0, sent=[])  # the message was removed: upload again
                    await _db(_save_meta, session_dir, meta)
            else:
                mid = sent[0][0]
                obj = SimpleNamespace(file_id=None, file_unique_id=None)
                rec = build_record(mid, name, folder, classify_by_extension(name), "document", obj, size)
                await _db(store.set_parts, mid, [(m, s) for m, s in sent])
                await _db(store.add_file, rec)
                await _db(store.log_upload, name, folder, size, "stored", None, mid)
                if needs_preview(rec):
                    try:
                        await make_preview(bot, rec, None, store)
                    except Exception:
                        log.warning("no preview for %s", mid)
                response = web.json_response({"file": _file_json(rec)})
            if response.status == 200:
                await _db(shutil.rmtree, session_dir, True)
            return response

    async def upload_status(request):
        found = await _db(_load_session, request.match_info["id"])
        if found is None:
            return _bad("That upload has ended.", 404)
        _dir, meta = found
        received = meta["received"] if meta.get("relay") else await _db(_received_bytes, request.match_info["id"])
        return web.json_response({"received": received, "size": meta["size"], "name": meta["name"]})

    async def upload_chunk(request):
        sid = request.match_info["id"]
        try:
            offset = int(request.query.get("offset", ""))
        except ValueError:
            return _bad("Bad request.")
        found = await _db(_load_session, sid)
        if found is None:
            return _bad("That upload has ended.", 404)
        body = await _read_capped(request.content, UPLOAD_CHUNK_MAX)
        if body is None:
            return _bad("Chunks are at most 4 MB.", 413)
        if found[1].get("relay"):
            return await _relay_chunk(sid, offset, body)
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
        task = sending.get(sid)
        if task is None:
            found = await _db(_load_session, sid)
            if found is None:
                return _bad("That upload has ended.", 404)
            session_dir, meta = found
            received = meta["received"] if meta.get("relay") else await _db(_received_bytes, sid)
            if received != meta["size"]:
                return web.json_response(
                    {"error": "The upload is not complete yet.", "received": received}, status=409)
            if not await _db(store.folder_exists, meta["folder"]):
                return _bad("That folder does not exist.", 404)
            force = request.query.get("force") == "1"
            if not meta.get("relay"):
                return await _send_session(session_dir, meta, force)
            # A second request may have started the job while this one was reading.
            task = sending.get(sid) or asyncio.create_task(_finish_relay(sid, session_dir, meta, force))
            sending[sid] = task
        if not task.done():
            return web.json_response({"processing": True}, status=202)
        sending.pop(sid, None)
        return task.result()

    async def upload_cancel(request):
        sid = request.match_info["id"]
        task = sending.pop(sid, None)
        if task is not None:
            task.cancel()
        session_dir = _session_dir(sid)
        found = await _db(_load_session, sid)
        if found and found[1].get("relay"):
            async with locks.setdefault(sid, asyncio.Lock()):
                found = await _db(_load_session, sid)  # gone if it was stored meanwhile
                if found:
                    await _drop_sent(found[1])
                    await _db(shutil.rmtree, session_dir, True)
        if session_dir is not None:
            await _db(shutil.rmtree, session_dir, True)
        return web.json_response({"ok": True})

    async def upload_log_view(_request):
        return web.json_response({"uploads": await _db(store.upload_log, 100)})

    async def save_link(request):
        """Save a public web link, the same way /save does in the chat."""
        body = await ctx.json(request)
        link = body.get("url") if body else None
        if not isinstance(link, str) or not link.strip() or len(link) > fetchurl.LINK_LIMIT:
            return _bad(f"Send a link of up to {fetchurl.LINK_LIMIT} characters.")
        try:
            saved = await fetchurl.save_link(bot, store, link.strip(), body.get("force") is True)
        except fetchurl.Duplicate as dup:
            return _bad(str(dup), 409)
        except ValueError as err:
            return _bad(str(err))
        except Exception:
            log.warning("could not save a link", exc_info=True)
            return _bad("Could not save that link. Try again.", 502)
        return web.json_response({"file": _file_json(saved.rec), "folder": saved.folder,
                                  "message": fetchurl.saved_text(saved)})

    app.router.add_post("/api/save-link", save_link)
    app.router.add_post("/api/upload", upload)
    app.router.add_post("/api/upload/start", upload_start)
    app.router.add_get("/api/upload/{id}", upload_status)
    app.router.add_delete("/api/upload/{id}", upload_cancel)
    app.router.add_post("/api/upload/{id}/chunk", upload_chunk)
    app.router.add_post("/api/upload/{id}/finish", upload_finish)
    app.router.add_get("/api/upload-log", upload_log_view)
