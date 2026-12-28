"""Incoming files: the upload queue, storing and duplicate questions."""

from __future__ import annotations

from errors import friendly
import asyncio
import json
import logging
import time

import uploadq
import views
from cards import make_preview, needs_duration, needs_preview
from captions import parse_caption
from inbox_rules import route_inbox
from collections import deque
from config import ARCHIVE_CHAT_ID
from media import MAGIC_AVAILABLE, classify_by_extension, detect_mime, guess_extension, mime_extension, mime_to_type
from paths import normalize_path, now_ist_iso
from session import INBOX, _upsert, owner_only, render, st_for
from store import Store
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup, Message, Update
from telegram.error import RetryAfter
from telegram.ext import ContextTypes

log = logging.getLogger(__name__)

dup_queue: dict[int, dict] = {}  # outlives menu resets, so queued files are not lost
BATCH_GAP = 15  # seconds of quiet before uploads start a new summary
STATUS_EVERY = 3  # seconds between progress edits
COPY_ATTEMPTS = 20  # flood-limit waits allowed per file
upload_queue: deque = deque()  # (msg, folder, force, row id in uploadq)
upload_run: dict | None = None
upload_task: asyncio.Task | None = None


async def _duplicate_choice(ctx, query, chat_id, st, key) -> None:
    queue = dup_queue.pop(query.from_user.id, None)
    if not queue or not queue["items"]:
        await render(ctx, query, chat_id, "⚠️ Nothing is waiting.", InlineKeyboardMarkup(views.back_menu_rows()))
        return
    if key == "skip":
        if upload_run is not None:
            upload_run["total"] -= upload_run["dups"]
            upload_run["dups"] = 0
        await render(ctx, query, chat_id, f"⏭ Skipped {len(queue['items'])} file(s).",
                     InlineKeyboardMarkup(views.back_menu_rows()))
        return
    for item in queue["items"]:
        enqueue_upload(ctx, item["msg"], item["folder"], force=True)
    await render(ctx, query, chat_id, f"📥 Storing {len(queue['items'])} duplicate(s)…",
                 InlineKeyboardMarkup(views.back_menu_rows()))


async def _queue_duplicate(ctx, msg, folder: str, existing: dict) -> None:
    queue = dup_queue.setdefault(msg.from_user.id, {"items": [], "message_id": None})
    queue["items"].append({"msg": msg, "folder": folder, "name": existing["filename"]})
    names = "\n".join(f"• {views.esc(i['name'][:60])}" for i in queue["items"][:10])
    count = len(queue["items"])
    more = f"\n...and {count - 10} more" if count > 10 else ""
    queue["message_id"] = await _upsert(
        ctx.bot, msg.chat.id, queue["message_id"],
        f"⚠️ {count} file(s) already in the archive:\n{names}{more}\n\nStore another copy?",
        InlineKeyboardMarkup([[B("📥 Store all", callback_data="dup:keep"),
                               B("⏭ Skip all", callback_data="dup:skip")]]),
    )


def build_record(message_id: int, filename: str, folder: str, file_type: str, kind: str, obj,
                 file_size: int | None, tags: str | None = None) -> dict:
    """The database record for a stored file. Chat and Mini App uploads both use this."""
    thumb = None
    if kind == "photo":
        thumb = obj.file_id
    elif kind in ("video", "document", "audio") and getattr(obj, "thumbnail", None):
        thumb = obj.thumbnail.file_id
    return {
        "message_id": message_id,
        "filename": filename,
        "folder": folder,
        "type": file_type,
        "stored_at": now_ist_iso(),
        "file_size": file_size,
        "favourite": False,
        "duration": getattr(obj, "duration", None),  # video, audio and voice
        "thumb_file_id": thumb,
        "file_unique_id": getattr(obj, "file_unique_id", None),
        "tags": tags,
        "send_file_id": obj.file_id,  # lets inline mode send the file without copying it
        "send_kind": kind,
        "extension": guess_extension(filename, kind, obj) or None,
    }


def _media_of(msg):
    if msg.document:
        return "document", msg.document
    if msg.video:
        return "video", msg.video
    if msg.audio:
        return "audio", msg.audio
    if msg.voice:
        return "voice", msg.voice
    if msg.sticker:
        return "sticker", msg.sticker
    if msg.photo:
        return "photo", msg.photo[-1]
    return None, None


async def on_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    uid = update.effective_user.id
    st = st_for(uid)
    if st.get("pending"):
        await update.message.reply_text("⚠️ Finish the current action first, or send /cancel.")
        return
    if st["mode"] == "store":
        folder = normalize_path(st["path"])
    else:
        folder = INBOX
        context.bot_data["store"].create_folder(INBOX)
    enqueue_upload(context, update.message, folder)


def enqueue_upload(ctx, msg, folder: str, force: bool = False, row_id: int | None = None) -> None:
    """Add a file to the upload queue and start the worker if it is idle."""
    global upload_run, upload_task
    if row_id is None and hasattr(msg, "to_json"):
        row_id = uploadq.add(msg.to_json(), folder, force)
    upload_queue.append((msg, folder, force, row_id))
    busy = upload_task is not None and not upload_task.done()
    if not busy and (upload_run is None or time.monotonic() - upload_run["at"] > BATCH_GAP):
        upload_run = {"total": 0, "stored": 0, "dups": 0, "failed": [], "folders": set(),
                      "message_id": None, "shown": 0.0, "at": 0.0, "last": ""}
    if force and upload_run["dups"]:
        upload_run["dups"] -= 1  # already counted when it was first received
    else:
        upload_run["total"] += 1
    if not busy:
        upload_task = asyncio.create_task(_upload_worker(ctx, msg.chat.id))


async def drain_uploads() -> None:
    """Wait until the queue is empty."""
    if upload_task is not None and not upload_task.done():
        await upload_task


async def resume_uploads(app) -> int:
    """Queue again whatever was waiting when the bot last stopped."""
    rows = uploadq.pending()
    for row_id, raw, folder, force in rows:
        try:
            msg = Message.de_json(json.loads(raw), app.bot)
        except Exception:
            log.warning("dropping an unreadable queued upload", exc_info=True)
            uploadq.remove(row_id)
            continue
        enqueue_upload(app, msg, folder, bool(force), row_id)
    return len(rows)


async def stop_uploads(app=None) -> None:
    """Stop the worker before the bot shuts down; unfinished uploads stay on disk."""
    if upload_task is not None and not upload_task.done():
        upload_task.cancel()
        try:
            await upload_task
        except asyncio.CancelledError:
            pass


async def _show_status(ctx, chat_id: int, run: dict, text: str) -> None:
    run["shown"] = time.monotonic()
    try:
        run["message_id"] = await _upsert(ctx.bot, chat_id, run["message_id"], text)
    except Exception as exc:
        log.warning("could not show upload status: %s", exc)


def _progress(run: dict) -> str:
    return f"⏳ Stored {run['stored']}/{run['total']}"


def _summary(run: dict) -> str:
    folders = run["folders"]
    where = views.esc(next(iter(folders))) if len(folders) == 1 else f"{len(folders)} folders"
    if run["total"] == 1 and run["stored"] == 1:
        return f"📥 Stored {run['last']} in {where}."
    count = run["stored"]
    if count == run["total"]:
        text = f"✅ Stored {count} files in {where}."
    else:
        text = f"📥 Stored {count}/{run['total']} files" + (f" in {where}." if folders else ".")
    if run["dups"]:
        text += f"\n⚠️ {run['dups']} duplicate(s) waiting for your choice."
    if run["failed"]:
        names = "\n".join(f"• {views.esc(n[:60])}" for n in run["failed"][:15])
        extra = len(run["failed"]) - 15
        text += f"\n❌ Not stored, please resend:\n{names}" + (f"\n...and {extra} more" if extra > 0 else "")
    return text


async def _upload_worker(ctx, chat_id: int) -> None:
    run = upload_run
    while upload_queue:
        msg, folder, force, row_id = upload_queue.popleft()
        try:
            await store_media(ctx, msg, folder, force, run)
        except Exception:
            log.exception("upload failed")
            run["failed"].append(_name_of(msg))
        uploadq.remove(row_id)  # not reached if the task is cancelled
        if upload_queue and time.monotonic() - run["shown"] >= STATUS_EVERY:
            await _show_status(ctx, chat_id, run, _progress(run))
    run["at"] = time.monotonic()
    # A lone duplicate already has its own question; no summary needed.
    if run["stored"] or run["failed"]:
        await _show_status(ctx, chat_id, run, _summary(run))


def _name_of(msg) -> str:
    kind, obj = _media_of(msg)
    return (msg.caption or "").strip() or getattr(obj, "file_name", None) or f"unnamed {kind}"


async def _copy_to_archive(ctx, msg, run: dict | None):
    """Copy to the archive group, waiting as long as Telegram asks when limited."""
    for attempt in range(1, COPY_ATTEMPTS + 1):
        try:
            return await ctx.bot.copy_message(
                chat_id=ARCHIVE_CHAT_ID, from_chat_id=msg.chat.id, message_id=msg.message_id
            )
        except RetryAfter as exc:
            if attempt == COPY_ATTEMPTS:
                raise
            wait = exc.retry_after
            wait = getattr(wait, "total_seconds", lambda: wait)() + 1
            if run is not None:
                await _show_status(ctx, msg.chat.id, run,
                                   f"{_progress(run)}\nTelegram limit, resuming in {int(wait)}s.")
            await asyncio.sleep(wait)


async def store_media(ctx, msg, folder: str, force: bool = False, run: dict | None = None) -> None:
    store: Store = ctx.bot_data["store"]
    kind, obj = _media_of(msg)
    if kind is None:
        await msg.reply_text("⚠️ That message has no file I can store.")
        return
    shortcut_folder, tags, caption_name = parse_caption(msg.caption)
    if shortcut_folder is not None:
        folder = shortcut_folder
        store.create_folder(folder)
    unique = getattr(obj, "file_unique_id", None)
    if not force and unique:
        dups = store.find_duplicates(unique)
        if dups:
            if run is not None:
                run["dups"] += 1
            store.log_upload(_name_of(msg), folder, getattr(obj, "file_size", None), "duplicate",
                             f"Already stored as {dups[0]['filename']}.")
            await _queue_duplicate(ctx, msg, folder, dups[0])
            return
    try:
        copied = await _copy_to_archive(ctx, msg, run)
    except Exception as exc:
        log.warning("could not store a file: %s", exc)
        store.log_upload(_name_of(msg), folder, getattr(obj, "file_size", None), "failed", friendly(exc))
        if run is None:
            await msg.reply_text(f"⚠️ Could not store that file. {friendly(exc)}")
        else:
            run["failed"].append(_name_of(msg))
        return

    file_type = kind
    filename = caption_name or getattr(obj, "file_name", None)
    if kind == "document":
        filename = filename or f"file_{copied.message_id}"
        ext_type = classify_by_extension(filename)
        if ext_type != "other":
            file_type = ext_type
        else:
            file_type = "other"
            detected = await _detect_document_type(ctx, obj.file_id)
            if detected:
                file_type = detected
    elif kind == "photo":
        filename = filename or f"photo_{copied.message_id}.jpg"
    elif kind == "video":
        filename = filename or f"video_{copied.message_id}.mp4"
    elif kind == "audio":
        filename = filename or f"audio_{copied.message_id}"
    elif kind == "voice":
        filename = filename or f"voice_{copied.message_id}.ogg"
    elif kind == "sticker":
        filename = filename or f"sticker_{copied.message_id}{obj.emoji or ''}"

    rec = build_record(copied.message_id, filename, folder, file_type, kind, obj,
                       getattr(obj, "file_size", None), ",".join(tags) or None)
    if folder == INBOX and shortcut_folder is None:
        target = route_inbox(filename, file_type, store.inbox_rules())
        if target is not None:
            folder = rec["folder"] = target
            store.create_folder(folder)
    if not rec["extension"]:  # nothing in the name or from Telegram: look inside
        rec["extension"] = await _detect_extension(ctx.bot, obj.file_id)
    store.add_file(rec)
    store.log_upload(rec["filename"] or _name_of(msg), rec["folder"], getattr(obj, "file_size", None),
                     "stored", None, copied.message_id)
    if needs_preview(rec) or needs_duration(rec):
        await make_preview(ctx.bot, rec, obj.file_id, store)
    if folder != INBOX:
        store.touch_folder(folder)
    if run is not None:
        run["stored"] += 1
        run["folders"].add(folder)
        run["last"] = f"{views.esc(filename)} ({file_type})"


async def _detect_extension(bot, file_id: str) -> str | None:
    """Read the start of a file. "" means it was read and not recognised, None that reading failed."""
    try:
        import httpx

        if not MAGIC_AVAILABLE:
            return None
        tg_file = await bot.get_file(file_id)
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(tg_file.file_path, headers={"Range": "bytes=0-8191"})
            resp.raise_for_status()
        return mime_extension(detect_mime(bytes(resp.content)))
    except Exception:
        return None


async def _detect_document_type(ctx, file_id: str) -> str | None:
    """Sniff the first bytes of a document with libmagic. Returns None on failure."""
    try:
        import httpx

        tg_file = await ctx.bot.get_file(file_id)
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(tg_file.file_path, headers={"Range": "bytes=0-1023"})
        mime = detect_mime(bytes(resp.content))
        return mime_to_type(mime) if mime else None
    except Exception:
        return None
