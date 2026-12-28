"""Backups, restore, scheduled maintenance, disk report and the archive group guard."""

from __future__ import annotations

import services
from dbthread import db
from errors import friendly

import asyncio
import logging
import os
import shutil
import sqlite3
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

import psutil
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus
from telegram.error import BadRequest, NetworkError, RetryAfter
from telegram.ext import ContextTypes

from cards import make_preview, needs_duration, needs_preview
from config import (
    ARCHIVE_CHAT_ID,
    BACKUP_DIR,
    BACKUP_KEEP,
    DB_FILE,
    DATA_DIR,
    IST,
    OWNER_ID,
)
from disk_report import render_disk_report
import offsite
from media import (
    MAGIC_AVAILABLE, MAGIC_WARNING, format_ago, format_bytes, format_uptime, guess_extension, name_extension,
)
from uploads import _detect_extension
from store import Store

log = logging.getLogger(__name__)
BOT_STARTED = time.time()


def _stamp() -> str:
    return datetime.now(IST).strftime("%Y%m%d-%H%M%S")


def make_snapshot(store: Store, label: str = "auto") -> Path:
    dest = BACKUP_DIR / f"stormdrive-{label}-{_stamp()}.sqlite"
    store.snapshot_to(dest)
    prune_backups()
    return dest


def prune_backups() -> None:
    for label in ("auto", "manual"):
        files = sorted(BACKUP_DIR.glob(f"stormdrive-{label}-*.sqlite"), key=lambda p: p.stat().st_mtime)
        for old in files[:-BACKUP_KEEP]:
            try:
                old.unlink()
            except OSError:
                pass


def snapshots() -> list[Path]:
    """Automatic and manual snapshots, newest first."""
    files = [p for label in ("auto", "manual") for p in BACKUP_DIR.glob(f"stormdrive-{label}-*.sqlite")]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def backup_health() -> list[str]:
    """Health of the five most recent snapshots. "missing" marks a slot not yet filled."""
    status = ["ok" if _is_valid_sqlite(p) else "corrupt" for p in snapshots()[:5]]
    return status + ["missing"] * (5 - len(status))


def backup_ages() -> list[str]:
    now = time.time()
    return [format_ago(int(now - p.stat().st_mtime)) for p in snapshots()[:5]]


def _is_valid_sqlite(path: Path) -> bool:
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = con.execute("PRAGMA quick_check").fetchone()
            tables = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='files'"
            ).fetchone()
        finally:
            con.close()
        return bool(row and row[0] == "ok" and tables)
    except sqlite3.Error:
        return False


async def purge_expired_trash(bot, store: Store) -> int:
    from config import TRASH_DAYS

    ids = await db(store.expired_trash, TRASH_DAYS)
    deleted, _kept = await services.delete_forever(bot, ARCHIVE_CHAT_ID, store, ids)
    return len(deleted)


async def daily_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    store: Store = context.bot_data["store"]
    try:
        removed = await purge_expired_trash(context.bot, store)
        count, total = await db(store.totals)
        await db(store.record_size_snapshot, total, count)
        snap = await db(make_snapshot, store, "auto")
        copied = await offsite.upload_snapshot(snap)
        off_site = "off-site copy saved" if copied else ("off-site copy failed" if offsite.enabled() else "")
        with open(snap, "rb") as fh:
            await context.bot.send_document(
                chat_id=OWNER_ID, document=fh, filename=snap.name,
                caption=f"🗄 Daily backup: {count} file(s). Trash purged: {removed}. {off_site}".rstrip(". ") + ".",
            )
    except Exception as exc:
        log.exception("daily job failed")
        await notify_owner(context.bot, f"⚠️ The daily backup failed.\n{friendly(exc)}\nSend /backup to try again.")


async def send_backup(bot, store: Store, label: str, caption: str) -> None:
    """Take a snapshot and send it to the owner's DM, the copy that survives a lost disk."""
    snap = await db(make_snapshot, store, label)
    with open(snap, "rb") as fh:
        await bot.send_document(chat_id=OWNER_ID, document=fh, filename=snap.name, caption=caption)


async def notify_owner(bot, text: str, waits: tuple[int, ...] = (5, 30, 120)) -> bool:
    """Send the owner a warning, trying again while Telegram cannot be reached."""
    for wait in (*waits, None):
        try:
            await bot.send_message(OWNER_ID, text)
            return True
        except Exception:
            if wait is None:
                log.exception("could not warn the owner")
                return False
            await asyncio.sleep(wait)


async def catch_up_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Back up shortly after startup if the last day has no snapshot (a missed 03:00 run)."""
    store: Store = context.bot_data["store"]
    newest = snapshots()[:1]
    count, _ = await db(store.totals)
    if not count or (newest and time.time() - newest[0].stat().st_mtime < 24 * 3600):
        return
    try:
        await send_backup(context.bot, store, "auto", f"🗄 Catch-up backup: {count} file(s).")
    except Exception as exc:
        log.exception("catch-up backup failed")
        await notify_owner(context.bot, f"⚠️ The catch-up backup failed.\n{friendly(exc)}\nSend /backup to try again.")


def register_jobs(app) -> None:
    app.job_queue.run_once(catch_up_job, when=30, name="catch-up-backup")
    app.job_queue.run_daily(daily_job, time=dtime(3, 0, tzinfo=IST), name="daily-maintenance")


async def startup_notices(app) -> None:
    if not MAGIC_AVAILABLE:
        try:
            await app.bot.send_message(OWNER_ID, f"⚠️ Notice: {MAGIC_WARNING}")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# /backup and /restore
# ---------------------------------------------------------------------------

async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        store: Store = context.bot_data["store"]
        snap = await db(make_snapshot, store, "manual")
        count, _ = await db(store.totals)
        with open(snap, "rb") as fh:
            await update.message.reply_document(
                document=fh, filename=snap.name,
                caption=f"🗄 Manual backup: {count} file(s). Reply to this file with /restore to restore it.",
            )
    except Exception as exc:
        log.exception("manual backup failed")
        await notify_owner(context.bot, f"⚠️ The backup failed.\n{friendly(exc)}\nSend /backup to try again.")


async def restore_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    replied = update.message.reply_to_message
    if not replied or not replied.document:
        await update.message.reply_text(
            "To restore, send a backup file (.sqlite from /backup, or an old .json) "
            "to this chat, then reply to that file with /restore."
        )
        return
    doc = replied.document
    name = (doc.file_name or "").lower()
    if not (name.endswith(".sqlite") or name.endswith(".json")):
        await update.message.reply_text("⚠️ The replied file must be a .sqlite or .json backup.")
        return
    if doc.file_size and doc.file_size > 200 * 1024 * 1024:
        await update.message.reply_text("⚠️ That file is too large to restore.")
        return
    status = await update.message.reply_text("⏳ Downloading and checking the backup...")
    staging = DATA_DIR / "restore-staging.sqlite"
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        await tg_file.download_to_drive(custom_path=str(staging.with_suffix(".download")))
        raw = staging.with_suffix(".download")
        if name.endswith(".json"):
            from migrate import migrate_from_json

            if staging.exists():
                staging.unlink()
            fresh = Store(staging)
            migrate_from_json(raw, fresh)
            fresh.close()
        else:
            shutil.move(str(raw), str(staging))
        if not _is_valid_sqlite(staging):
            raise ValueError("the file is not a valid StormDrive database")
    except Exception as exc:
        await status.edit_text(f"⚠️ Could not restore that file.\n{friendly(exc)}")
        for p in (staging, staging.with_suffix(".download")):
            if p.exists():
                p.unlink()
        return

    store: Store = context.bot_data["store"]
    pre = BACKUP_DIR / f"stormdrive-pre-restore-{_stamp()}.sqlite"
    try:
        await db(store.replace_database, staging, pre)
    except Exception as exc:
        log.exception("restore failed")
        staging.unlink(missing_ok=True)
        await status.edit_text(f"⚠️ Could not restore that file. Your drive is unchanged.\n{friendly(exc)}")
        return
    count, _ = store.totals()
    await status.edit_text(
        f"✅ Restored {count} file(s). The previous database is saved as {pre.name}."
    )


# ---------------------------------------------------------------------------
# /disk
# ---------------------------------------------------------------------------

def archive_details(store: Store, files: list[dict]) -> dict:
    """Trash, duplicate, sharing and organisation figures for the report."""
    from config import TRASH_DAYS

    trash = store.list_trash()
    soon = (datetime.now(IST) - timedelta(days=TRASH_DAYS - 7)).isoformat(timespec="seconds")
    extras = [f for group in store.duplicate_groups() for f in group[1:]]
    now = datetime.now(IST).isoformat(timespec="seconds")
    return {
        "trash_count": len(trash),
        "trash_size": sum(f.get("file_size") or 0 for f in trash),
        "trash_soon": sum(1 for f in trash if f["deleted_at"] < soon),
        "dup_count": len(extras),
        "dup_size": sum(f.get("file_size") or 0 for f in extras),
        "file_links": sum(1 for f in files if f.get("share_token")
                          and (not f.get("share_expires_at") or f["share_expires_at"] > now)),
        "folder_links": store.count_folder_shares(),
        "tagged": sum(1 for f in files if f.get("tags")),
        "noted": sum(1 for f in files if f.get("note")),
        "pinned": len(store.pins()),
    }


def disk_data(store: Store) -> dict:
    import shutil as _sh

    vol = str(DATA_DIR.resolve())
    try:
        total_disk, used_disk, free_disk = _sh.disk_usage(vol)
    except Exception:
        total_disk = used_disk = free_disk = 0
    try:
        ram = format_bytes(psutil.Process().memory_info().rss)
    except Exception:
        ram = "n/a"

    files = store.all_files()
    known = [f["file_size"] for f in files if f.get("file_size") is not None]
    type_counts: dict[str, int] = {}
    type_sizes: dict[str, int] = {}
    from media import effective_type

    for f in files:
        t = effective_type(f)
        type_counts[t] = type_counts.get(t, 0) + 1
        if f.get("file_size"):
            type_sizes[t] = type_sizes.get(t, 0) + f["file_size"]
    top5 = sorted(
        ((f["filename"], f["file_size"]) for f in files if f.get("file_size")),
        key=lambda x: -x[1],
    )[:5]
    dated = [f for f in files if f.get("stored_at")]
    oldest = min(dated, key=lambda x: x["stored_at"], default=None)
    newest = max(dated, key=lambda x: x["stored_at"], default=None)
    db_files = []
    for p in [DB_FILE, Path(str(DB_FILE) + "-wal")]:
        if p.exists():
            db_files.append((p.name, p.stat().st_size))
    last_save = DB_FILE.stat().st_mtime if DB_FILE.exists() else None
    return {
        "vol_dir": str(DATA_DIR.resolve()),
        "uptime": format_uptime(int(time.time() - BOT_STARTED)),
        "used_disk": used_disk,
        "total_disk": total_disk,
        "free_disk": free_disk,
        "file_count": len(files),
        "tg_total": sum(known),
        "unknown_count": len(files) - len(known),
        "ram_str": ram,
        "type_counts": type_counts,
        "type_sizes": type_sizes,
        "top5": top5,
        "oldest": (oldest["stored_at"][:10], oldest["filename"]) if oldest else None,
        "newest": (newest["stored_at"][:10], newest["filename"]) if newest else None,
        "db_files": db_files,
        "last_save_str": format_ago(int(time.time() - last_save)) if last_save else "n/a",
        "backup_health": backup_health(),
        "backup_ages": backup_ages(),
        **archive_details(store, files),
        "db_path_env": os.environ.get("DB_PATH"),
        "timestamp": datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
        "size_history": store.size_history(30),
    }


async def disk_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_disk_report(update.effective_message, context)


async def send_disk_report(message, context: ContextTypes.DEFAULT_TYPE) -> None:
    import io

    store: Store = context.bot_data["store"]
    png = render_disk_report(await db(disk_data, store))
    await message.reply_photo(
        photo=io.BytesIO(png), caption="💾 Disk report",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("🗄 Back up now", callback_data="bknow"),
            InlineKeyboardButton("🏠 Main menu", callback_data="menu"),
        ]]),
    )


# ---------------------------------------------------------------------------
# Archive group guard and /joinme
# ---------------------------------------------------------------------------

async def _create_invite(bot, attempts: int = 3) -> str:
    """A single-use invite link. Retries when Telegram cannot be reached."""
    for attempt in range(1, attempts + 1):
        try:
            invite = await bot.create_chat_invite_link(
                ARCHIVE_CHAT_ID, creates_join_request=False, member_limit=1)
            return invite.invite_link
        except BadRequest:  # a subclass of NetworkError, but retrying cannot help
            raise
        except NetworkError:
            if attempt == attempts:
                raise
            await asyncio.sleep(attempt)


async def joinme_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    bot = context.bot
    try:
        link = await _create_invite(bot)
    except Exception as exc:
        log.warning("could not create an invite link", exc_info=True)
        hint = friendly(exc)
        if isinstance(exc, BadRequest):
            hint += "\nCheck that the bot is an admin of the archive group and can invite users."
        await update.message.reply_text(f"⚠️ Could not create an invite link.\n{hint}")
        return
    await update.message.reply_text(
        f"🔐 Single-use invite link for the archive group:\n{link}\n\n"
        "After you join, you will be promoted to admin. Anyone else who joins is removed."
    )
    try:
        member = await bot.get_chat_member(ARCHIVE_CHAT_ID, OWNER_ID)
        if member.status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR):
            await promote_owner(bot)
    except Exception:
        pass


async def promote_owner(bot) -> None:
    try:
        await bot.promote_chat_member(
            chat_id=ARCHIVE_CHAT_ID, user_id=OWNER_ID,
            can_manage_chat=True, can_change_info=True, can_post_messages=True,
            can_edit_messages=True, can_delete_messages=True, can_invite_users=True,
            can_restrict_members=True, can_pin_messages=True,
            can_promote_members=True, can_manage_video_chats=True,
        )
    except Exception:
        pass


async def protect_archive_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    event = update.chat_member
    if event.chat.id != ARCHIVE_CHAT_ID:
        return
    new, old = event.new_chat_member, event.old_chat_member
    user, bot = new.user, context.bot
    joined = {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR}
    was_outside = old.status in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}
    if not (was_outside and new.status in joined) or user.is_bot:
        return
    if user.id == OWNER_ID:
        await promote_owner(bot)
        return
    try:
        await bot.ban_chat_member(ARCHIVE_CHAT_ID, user.id)
        await bot.unban_chat_member(ARCHIVE_CHAT_ID, user.id)
    except Exception:
        pass
    try:
        username = f" (@{user.username})" if user.username else ""
        await bot.send_message(
            OWNER_ID,
            f"🚨 Intruder alert: {user.full_name}{username} (ID {user.id}) tried to join the archive group and was removed.",
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# /check: list records whose archive message is gone (reports only, changes nothing)
# ---------------------------------------------------------------------------

_MISSING_ERRORS = ("message to forward not found", "message to copy not found", "message_id_invalid")
_check_task: asyncio.Task | None = None
_backfill_task: asyncio.Task | None = None


async def _message_state(bot, mid: int) -> str:
    """"ok", "missing" or "unknown" for one archive message."""
    for _ in range(5):
        try:
            copied = await bot.forward_message(
                chat_id=OWNER_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid,
                disable_notification=True,
            )
        except RetryAfter as exc:
            wait = exc.retry_after
            await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 1)
            continue
        except Exception as exc:
            return "missing" if any(e in str(exc).lower() for e in _MISSING_ERRORS) else "unknown"
        try:
            await bot.delete_message(chat_id=OWNER_ID, message_id=copied.message_id)
        except Exception:
            pass
        return "ok"
    return "unknown"


async def _run_check(bot, store: Store, progress) -> None:
    records = await db(store.all_files, include_trashed=True)
    missing, working, unknown = [], set(), 0
    for number, rec in enumerate(records, start=1):
        state = await _message_state(bot, rec["message_id"])
        if state == "ok":
            working.add(rec.get("file_unique_id"))
        elif state == "missing":
            missing.append(rec)
        else:
            unknown += 1
        if number % 25 == 0:
            try:
                await progress.edit_text(f"⏳ Checked {number}/{len(records)}...")
            except Exception:
                pass
    summary = f"Checked {len(records)} file(s): {len(missing)} missing, {unknown} could not be checked."
    await progress.edit_text(summary)
    working.discard(None)
    lines = []
    for rec in missing:
        note = " (in Trash)" if rec.get("deleted_at") else ""
        if rec.get("file_unique_id") in working:
            note += " (another copy works)"
        lines.append(f"• {rec['folder']}/{rec['filename']}{note}")
    text = ""
    for line in lines:
        if len(text) + len(line) > 3500:
            await bot.send_message(OWNER_ID, text)
            text = ""
        text += line[:300] + "\n"
    if text:
        await bot.send_message(OWNER_ID, text)


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    global _check_task
    if _check_task is not None and not _check_task.done():
        await update.message.reply_text("⏳ A check is already running.")
        return
    store: Store = context.bot_data["store"]
    progress = await update.message.reply_text("⏳ Checking the archive. Nothing will be changed.")
    # In the background, so the menus keep working.
    _check_task = asyncio.create_task(_run_check(context.bot, store, progress))


# ---------------------------------------------------------------------------
# /backfill: fill in thumbnails, duration and sizes for records stored by older versions
# ---------------------------------------------------------------------------

async def backfill_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    global _backfill_task
    if _backfill_task is not None and not _backfill_task.done():
        await update.message.reply_text("⏳ A backfill is already running.")
        return
    store: Store = context.bot_data["store"]
    records = await db(store.all_files, include_trashed=True)
    named = 0
    for rec in records:  # a name that already has an extension needs nothing from Telegram
        if rec.get("extension") is None and name_extension(rec["filename"]):
            rec["extension"] = name_extension(rec["filename"])
            await db(store.update_file, rec["message_id"], extension=rec["extension"])
            named += 1
    todo = [
        f for f in records
        if f.get("extension") is None
        or f.get("thumb_file_id") is None or f.get("file_size") is None
        or needs_duration(f)
        or f.get("send_file_id") is None
    ]
    if not todo:
        extra = f" Added {named} extension(s) from file names." if named else ""
        await update.message.reply_text(f"✅ Nothing to backfill. Every record already has its details.{extra}")
        return
    progress = await update.message.reply_text(
        f"⏳ Backfilling {len(todo)} record(s). You can keep using the bot.")
    _backfill_task = asyncio.create_task(_run_backfill(context, store, todo, progress))


async def _forward(bot, mid: int):
    """Forward an archive message to the owner, waiting out the flood limit."""
    for _ in range(5):
        try:
            return await bot.forward_message(
                chat_id=OWNER_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid,
                disable_notification=True,
            )
        except RetryAfter as exc:
            wait = exc.retry_after
            await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 1)
    raise RuntimeError("still rate limited")


async def _run_backfill(context, store: Store, todo: list[dict], progress) -> None:
    done = failed = made = extensions = 0
    for number, rec in enumerate(todo, start=1):
        mid = rec["message_id"]
        if number % 10 == 0:
            try:
                await progress.edit_text(f"⏳ Backfilling {number}/{len(todo)}...")
            except Exception:
                pass
        try:
            # forward_message (unlike copy_message) returns a full Message,
            # so the media details can be read from it.
            copied = await _forward(context.bot, mid)
        except Exception:
            failed += 1
            continue
        try:
            media = None
            kind = None
            for attr in ("video", "document", "audio", "voice", "sticker"):
                media = getattr(copied, attr, None)
                if media is not None:
                    kind = attr
                    break
            photos = getattr(copied, "photo", None) or []
            photo = photos[-1] if photos else None
            changes: dict = {}
            if media is not None:
                changes["send_file_id"] = media.file_id
                changes["send_kind"] = kind
                if getattr(media, "file_size", None) is not None:
                    changes["file_size"] = media.file_size
                if getattr(media, "file_unique_id", None):
                    changes["file_unique_id"] = media.file_unique_id
                thumb = getattr(media, "thumbnail", None)
                if thumb is not None:
                    changes["thumb_file_id"] = thumb.file_id
                if getattr(media, "duration", None) is not None:
                    changes["duration"] = media.duration
            elif photo is not None:
                changes["send_file_id"] = photo.file_id
                changes["send_kind"] = "photo"
                changes["file_size"] = photo.file_size
                changes["thumb_file_id"] = photo.file_id
                changes["file_unique_id"] = photo.file_unique_id
            if not rec.get("extension"):
                item, found_as = (media, kind) if media is not None else (photo, "photo")
                if item is not None:
                    extension = guess_extension(rec["filename"], found_as, item)
                    if not extension:
                        extension = await _detect_extension(context.bot, item.file_id)
                    if extension is not None:
                        changes["extension"] = extension
                        extensions += bool(extension)
            if changes:
                await db(store.update_file, mid, **changes)
            merged = {**rec, **changes}
            if media is not None and (needs_preview(merged) or needs_duration(merged)):
                if await make_preview(context.bot, merged, media.file_id, store):
                    made += 1
            done += 1
        except Exception:
            log.warning("backfill failed for %s", mid, exc_info=True)
            failed += 1
        finally:
            try:
                await context.bot.delete_message(chat_id=OWNER_ID, message_id=copied.message_id)
            except Exception:
                pass
    await progress.edit_text(f"Backfill finished: {done} updated, {failed} could not be read, "
                             f"{made} preview(s) created, {extensions} extension(s) added.")
