"""Wiring for the Telegram handlers. The logic lives in the modules imported here."""

from __future__ import annotations

import asyncio

from archive import disk_command
from inline import on_inline
from commands import (
    cancel_command,
    help_command,
    menu_command,
    recent_command,
    search_command,
    start_command,
    stats_command,
    trash_command,
)
from router import on_callback
from session import fresh_state, st_for, user_state
from textinput import on_text
from uploads import store_media, drain_uploads, dup_queue, on_media, resume_uploads, stop_uploads

# Also re-exported for main.py and the tests.
__all__ = [
    "asyncio",
    "build_handlers",
    "drain_uploads",
    "dup_queue",
    "fresh_state",
    "on_callback",
    "on_media",
    "on_text",
    "resume_uploads",
    "st_for",
    "start_command",
    "stop_uploads",
    "store_media",
    "user_state",
]


def build_handlers():
    from telegram.ext import CallbackQueryHandler, CommandHandler, InlineQueryHandler, MessageHandler, filters

    stormfilter = (
        filters.Document.ALL | filters.PHOTO | filters.VIDEO | filters.AUDIO
        | filters.VOICE | filters.Sticker.ALL
    ) & ~filters.COMMAND
    new_only = filters.UpdateType.MESSAGE  # an edited message is not a new request
    # Files and text are taken from the private chat only, never from posts in the archive group.
    private = new_only & filters.ChatType.PRIVATE
    return [
        CommandHandler("start", start_command, filters=new_only),
        CommandHandler("menu", menu_command, filters=new_only),
        CommandHandler("cancel", cancel_command, filters=new_only),
        CommandHandler("help", help_command, filters=new_only),
        CommandHandler("recent", recent_command, filters=new_only),
        CommandHandler("stats", stats_command, filters=new_only),
        CommandHandler("search", search_command, filters=new_only),
        CommandHandler("trash", trash_command, filters=new_only),
        CommandHandler("disk", disk_command, filters=new_only),
        CallbackQueryHandler(on_callback),
        InlineQueryHandler(on_inline),
        MessageHandler(stormfilter & private, on_media),
        MessageHandler(filters.TEXT & ~filters.COMMAND & private, on_text),
    ]
