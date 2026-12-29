"""StormDrive entry point: wiring only. Logic lives in the other modules."""

from __future__ import annotations

from errors import friendly
import logging
import os
import shutil
from datetime import datetime

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    ChatMemberHandler,
    CommandHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

import archive
import docindex
import fetchurl
from commands import rule_command
import miniapp
from config import BACKUP_DIR, BOT_TOKEN, DB_FILE, IST, LEGACY_JSON, OWNER_ID
from handlers import build_handlers, resume_uploads, stop_uploads
from migrate import migrate_from_json
from session import drop_prompt, load_state, save_state_handler, stop_state
from store import Store

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
# httpx logs every request URL at INFO, and the Bot API URL carries the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("stormdrive")


def _set_aside() -> None:
    """Keep a copy of the unreadable database and its journal files."""
    stamp = datetime.now(IST).strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        path = DB_FILE.with_name(DB_FILE.name + suffix)
        if not path.exists():
            continue
        copy = path.with_name(f"{DB_FILE.name}.broken-{stamp}{suffix}")
        shutil.copy2(path, copy)
        if suffix:  # an old journal would damage the restored database
            path.unlink()


def open_store() -> Store:
    """Open the database, restoring the newest valid automatic backup if it fails.

    Never deletes data: the unreadable file is copied first, and with no usable
    backup the bot stops instead of starting empty.
    """
    # A folder that cannot be written is a deployment problem (for example a volume owned by
    # another user), not a damaged database. Stop with a clear message instead of restoring.
    if not os.access(DB_FILE.parent, os.W_OK | os.X_OK):
        raise SystemExit(f"The data folder {DB_FILE.parent} is not writable by this user. "
                         "Check the volume's permissions and mount path (it should be /data).")
    try:
        store = Store(DB_FILE)
        store.totals()
        return store
    except Exception as exc:
        log.error("database could not be opened (%s); trying the newest backup", exc)
        for candidate in sorted(BACKUP_DIR.glob("stormdrive-*.sqlite"),
                                key=lambda p: p.stat().st_mtime, reverse=True):
            if archive._is_valid_sqlite(candidate):
                _set_aside()
                shutil.copy2(candidate, DB_FILE)
                log.warning("restored database from %s", candidate.name)
                return Store(DB_FILE)
        raise SystemExit(f"Cannot open {DB_FILE} and there is no usable backup. "
                         "The file has been left as it is.") from exc


def build_store() -> Store:
    store = open_store()
    if LEGACY_JSON and LEGACY_JSON.exists():
        import_legacy_once(store, LEGACY_JSON)
    return store


def import_legacy_once(store: Store, json_path) -> None:
    """Import the old JSON file one time, so deleted files never come back."""
    marker = json_path.with_name(json_path.name + ".imported")
    if marker.exists():
        return
    # A database that already holds files was filled by an earlier start.
    if not store.all_files(include_trashed=True):
        imported = migrate_from_json(json_path, store)
        if not imported:
            return
        log.info("imported %s record(s) from %s", imported, json_path.name)
    marker.touch()


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands([
        BotCommand("start", "Open the menu"),
        BotCommand("menu", "Main menu"),
        BotCommand("search", "Search file names"),
        BotCommand("recent", "Recently stored files"),
        BotCommand("trash", "Deleted files"),
        BotCommand("stats", "Archive statistics"),
        BotCommand("disk", "Disk and archive report"),
        BotCommand("backup", "Send a database backup"),
        BotCommand("restore", "Restore from a backup file"),
        BotCommand("joinme", "Invite link for the archive group"),
        BotCommand("backfill", "Fill in details for older files"),
        BotCommand("check", "Find files missing from the archive"),
        BotCommand("save", "Save a file from a web link"),
        BotCommand("rule", "Auto-sort rules for new files"),
        BotCommand("cancel", "Cancel the current prompt"),
        BotCommand("help", "Help"),
    ])
    await archive.startup_notices(app)
    await resume_uploads(app)
    await miniapp.start(app)


async def on_error(update, context) -> None:
    log.error("unhandled error", exc_info=context.error)
    if isinstance(update, Update) and update.effective_user and update.effective_user.id == OWNER_ID:
        try:
            await context.bot.send_message(OWNER_ID, f"⚠️ {friendly(context.error)}")
        except Exception:
            log.warning("could not report an error", exc_info=True)


async def _on_stop(app) -> None:
    await stop_uploads(app)
    stop_state()


def main() -> None:
    store = build_store()
    load_state()
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_stop(_on_stop)
        .post_shutdown(miniapp.stop)
        .build()
    )
    app.bot_data["store"] = store
    app.add_error_handler(on_error)
    # A new command abandons an open prompt, before the command itself runs.
    app.add_handler(MessageHandler(filters.User(OWNER_ID) & filters.COMMAND, drop_prompt), group=-1)
    for handler in build_handlers():
        app.add_handler(handler)
    # Runs after every update, so the folder and selection survive a restart.
    app.add_handler(TypeHandler(Update, save_state_handler), group=10)
    owner = filters.User(OWNER_ID) & filters.UpdateType.MESSAGE
    app.add_handler(CommandHandler("backup", archive.backup_command, filters=owner))
    app.add_handler(CommandHandler("restore", archive.restore_command, filters=owner))
    app.add_handler(CommandHandler("joinme", archive.joinme_command, filters=owner))
    app.add_handler(CommandHandler("backfill", archive.backfill_command, filters=owner))
    app.add_handler(CommandHandler("rule", rule_command, filters=owner))
    app.add_handler(CommandHandler("check", archive.check_command, filters=owner))
    app.add_handler(ChatMemberHandler(archive.protect_archive_group, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CommandHandler("save", fetchurl.save_command, filters=owner))
    archive.register_jobs(app)
    docindex.register_jobs(app)
    log.info("StormDrive started at %s", datetime.now(IST).isoformat(timespec="seconds"))
    app.run_polling(allowed_updates=Update.ALL_TYPES)



if __name__ == "__main__":
    main()
