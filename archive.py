"""Backups, restore, scheduled maintenance, disk report and the archive group guard."""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import time
from datetime import datetime, time as dtime
from pathlib import Path

import psutil
from telegram import Update
from telegram.constants import ChatMemberStatus
from telegram.ext import ContextTypes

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
from media import MAGIC_AVAILABLE, MAGIC_WARNING, format_ago, format_bytes, format_uptime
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
    files = sorted(BACKUP_DIR.glob("stormdrive-auto-*.sqlite"), key=lambda p: p.stat().st_mtime)
    for old in files[:-BACKUP_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass


def backup_health() -> list[str]:
    """Health of the most recent automatic snapshots, newest first."""
    files = sorted(BACKUP_DIR.glob("stormdrive-auto-*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    status = []
    for p in files[:5]:
        status.append("ok" if _is_valid_sqlite(p) else "corrupt")
    while len(status) < 5:
        status.append("missing")
    return status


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

    ids = store.purge_trash(TRASH_DAYS)
    for mid in ids:
        try:
            await bot.delete_message(ARCHIVE_CHAT_ID, mid)
        except Exception:
            pass
    return len(ids)


async def daily_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    store: Store = context.bot_data["store"]
    try:
        removed = await purge_expired_trash(context.bot, store)
        count, total = store.totals()
        store.record_size_snapshot(total, count)
        snap = make_snapshot(store, "auto")
        with open(snap, "rb") as fh:
            await context.bot.send_document(
                chat_id=OWNER_ID, document=fh, filename=snap.name,
                caption=f"🗄 Daily backup: {count} file(s). Trash purged: {removed}.",
            )
    except Exception:
        log.exception("daily job failed")


def register_jobs(app) -> None:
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
    store: Store = context.bot_data["store"]
    snap = make_snapshot(store, "manual")
    count, _ = store.totals()
    with open(snap, "rb") as fh:
        await update.message.reply_document(
            document=fh, filename=snap.name,
            caption=f"🗄 Manual backup: {count} file(s). Reply to this file with /restore to restore it.",
        )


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
        await status.edit_text(f"Could not restore that file: {exc}")
        for p in (staging, staging.with_suffix(".download")):
            if p.exists():
                p.unlink()
        return

    old: Store = context.bot_data["store"]
    old.close()
    pre = BACKUP_DIR / f"stormdrive-pre-restore-{_stamp()}.sqlite"
    if DB_FILE.exists():
        shutil.copy2(DB_FILE, pre)
    for suffix in ("-wal", "-shm"):
        side = Path(str(DB_FILE) + suffix)
        if side.exists():
            side.unlink()
    os.replace(staging, DB_FILE)
    context.bot_data["store"] = Store(DB_FILE)
    count, _ = context.bot_data["store"].totals()
    await status.edit_text(
        f"✅ Restored {count} file(s). The previous database is saved as {pre.name}."
    )


# ---------------------------------------------------------------------------
# /disk
# ---------------------------------------------------------------------------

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
        "db_path_env": os.environ.get("DB_PATH"),
        "timestamp": datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
        "size_history": store.size_history(30),
    }


async def disk_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_disk_report(update.effective_message, context)


async def send_disk_report(message, context: ContextTypes.DEFAULT_TYPE) -> None:
    import io

    store: Store = context.bot_data["store"]
    png = render_disk_report(disk_data(store))
    await message.reply_photo(photo=io.BytesIO(png), caption="💾 Disk report")


# ---------------------------------------------------------------------------
# Archive group guard and /joinme
# ---------------------------------------------------------------------------

async def joinme_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    bot = context.bot
    try:
        invite = await bot.create_chat_invite_link(ARCHIVE_CHAT_ID, creates_join_request=False, member_limit=1)
        link = invite.invite_link
    except Exception as exc:
        await update.message.reply_text(f"Could not create an invite link: {exc}")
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
# /backfill: fill in thumbnails, duration and sizes for records stored by older versions
# ---------------------------------------------------------------------------

async def backfill_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    store: Store = context.bot_data["store"]
    todo = [
        f for f in store.all_files(include_trashed=True)
        if f.get("thumb_file_id") is None or f.get("file_size") is None
        or (f.get("type") in ("video",) and f.get("duration") is None)
    ]
    if not todo:
        await update.message.reply_text("✅ Nothing to backfill. Every record already has its details.")
        return
    progress = await update.message.reply_text(f"⏳ Backfilling {len(todo)} record(s). This may take a while.")
    done = failed = 0
    for rec in todo:
        mid = rec["message_id"]
        try:
            # forward_message (unlike copy_message) returns a full Message,
            # so the media details can be read from it.
            copied = await context.bot.forward_message(
                chat_id=OWNER_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid
            )
        except Exception:
            failed += 1
            continue
        try:
            media = None
            for attr in ("video", "document", "audio", "voice", "sticker"):
                media = getattr(copied, attr, None)
                if media is not None:
                    break
            photos = getattr(copied, "photo", None) or []
            photo = photos[-1] if photos else None
            changes: dict = {}
            if media is not None:
                if getattr(media, "file_size", None) is not None:
                    changes["file_size"] = media.file_size
                if getattr(media, "file_unique_id", None):
                    changes["file_unique_id"] = media.file_unique_id
                thumb = getattr(media, "thumbnail", None)
                if thumb is not None:
                    changes["thumb_file_id"] = thumb.file_id
                if getattr(media, "duration", None) is not None and rec.get("type") == "video":
                    changes["duration"] = media.duration
            elif photo is not None:
                changes["file_size"] = photo.file_size
                changes["thumb_file_id"] = photo.file_id
                changes["file_unique_id"] = photo.file_unique_id
            if changes:
                store.update_file(mid, **changes)
            done += 1
        finally:
            try:
                await context.bot.delete_message(chat_id=OWNER_ID, message_id=copied.message_id)
            except Exception:
                pass
    await progress.edit_text(f"Backfill finished: {done} updated, {failed} could not be read.")
