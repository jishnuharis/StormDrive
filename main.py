"""StormDrive entry point: wiring only. Logic lives in the other modules."""

from __future__ import annotations

import logging
import shutil
from datetime import datetime

from telegram import BotCommand, Update
from telegram.ext import Application, ChatMemberHandler, CommandHandler, filters

import archive
from config import BACKUP_DIR, BOT_TOKEN, DB_FILE, IST, LEGACY_JSON, OWNER_ID
from handlers import build_handlers
from migrate import migrate_from_json
from store import Store

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
log = logging.getLogger("stormdrive")


def open_store() -> Store:
    """Open the database, restoring the newest valid automatic backup if it is corrupt."""
    try:
        store = Store(DB_FILE)
        store.totals()
        return store
    except Exception as exc:
        log.error("database could not be opened (%s); trying the newest backup", exc)
        for candidate in sorted(BACKUP_DIR.glob("stormdrive-*.sqlite"),
                                key=lambda p: p.stat().st_mtime, reverse=True):
            if archive._is_valid_sqlite(candidate):
                shutil.copy2(candidate, DB_FILE)
                log.warning("restored database from %s", candidate.name)
                return Store(DB_FILE)
        log.error("no valid backup found; starting an empty database")
        DB_FILE.unlink(missing_ok=True)
        return Store(DB_FILE)


def build_store() -> Store:
    store = open_store()
    if LEGACY_JSON and LEGACY_JSON.exists():
        imported = migrate_from_json(LEGACY_JSON, store)
        log.info("imported %s record(s) from %s", imported, LEGACY_JSON.name)
    return store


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
        BotCommand("cancel", "Cancel the current prompt"),
        BotCommand("help", "Help"),
    ])
    await archive.startup_notices(app)


def main() -> None:
    store = build_store()
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )
    app.bot_data["store"] = store
    for handler in build_handlers():
        app.add_handler(handler)
    owner = filters.User(OWNER_ID)
    app.add_handler(CommandHandler("backup", archive.backup_command, filters=owner))
    app.add_handler(CommandHandler("restore", archive.restore_command, filters=owner))
    app.add_handler(CommandHandler("joinme", archive.joinme_command, filters=owner))
    app.add_handler(CommandHandler("backfill", archive.backfill_command, filters=owner))
    app.add_handler(CommandHandler("check", archive.check_command, filters=owner))
    app.add_handler(ChatMemberHandler(archive.protect_archive_group, ChatMemberHandler.CHAT_MEMBER))
    archive.register_jobs(app)
    log.info("StormDrive started at %s", datetime.now(IST).isoformat(timespec="seconds"))
    app.run_polling(allowed_updates=Update.ALL_TYPES)



if __name__ == "__main__":
    main()
