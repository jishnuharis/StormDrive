"""Slash commands."""

from __future__ import annotations

import os
import time

import uploadq
import views
from config import RECENT_N
from screens import home, show_results
from session import _remember, owner_only, st_for, user_state
from sharing import _open_folder_share, _open_share, forget_prompt
from store import Store
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, WebAppInfo
from telegram.ext import ContextTypes
from uploads import dup_queue, upload_queue


FOLDER_SHARE_COOLDOWN = 30  # seconds, per user
_last_folder_share: dict[int, float] = {}


def _about_button(update: Update) -> InlineKeyboardMarkup | None:
    """Visitors may open the Mini App, which shows them only the About page."""
    url = os.environ.get("PUBLIC_URL", "").strip()
    if not url or update.effective_chat.type != "private":
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton("ℹ️ About StormDrive", web_app=WebAppInfo(url=url))]])


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
    forget_prompt(update.effective_user.id)
    if args and args[0].startswith("d_"):
        uid, now = update.effective_user.id, time.monotonic()
        if now - _last_folder_share.get(uid, float("-inf")) < FOLDER_SHARE_COOLDOWN:
            await update.message.reply_text("⏳ Please wait a bit before opening another folder.")
            return
        _last_folder_share[uid] = now
        # Sending a big folder can take minutes, so it must not hold up other updates.
        context.application.create_task(
            _open_folder_share(update, context, args[0][2:]), update=update
        )
        return
    if args and args[0].startswith("f_"):
        await _open_share(update, context, args[0][2:])
        return
    if not owner_only(update):
        await update.message.reply_text("⛔ Unauthorized.", reply_markup=_about_button(update))
        return
    user_state.pop(update.effective_user.id, None)
    await home(context, None, update.effective_chat.id)


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    user_state.pop(update.effective_user.id, None)
    await home(context, None, update.effective_chat.id)


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    st = st_for(update.effective_user.id)
    st["pending"] = None
    st["pending_data"] = None
    dup_queue.pop(update.effective_user.id, None)
    upload_queue.clear()
    uploadq.clear()
    await update.message.reply_text("❌ Cancelled.",
                                    reply_markup=views.main_menu(context.bot_data["store"].pins()))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    await update.message.reply_text(
        "<b>StormDrive help</b>\n\n"
        "/start or /menu: main menu\n"
        "/search: search names, tags, notes and document text\n"
        "/recent: latest files\n"
        "/stats: folder statistics\n"
        "/trash: deleted files (kept for 30 days)\n"
        "/backup: send a database backup\n"
        "/restore: reply to a backup file with this command\n"
        "/disk: disk and archive report\n"
        "/joinme: invite link for the archive group\n"
        "/backfill: fill in thumbnails, sizes and extensions for files stored by older versions\n"
        "/check: list files missing from the archive group\n"
        "/save https://…: store a file from a web link (50 MB at most); add force to store a copy again\n"
        "/rule *cn*.pdf College/CN: sort matching new files into a folder\n"
        "/cancel: cancel the current prompt\n\n"
        "Tags and notes are on each file. Pin and share folders from Folder options.\n"
        "Send a file with a caption like /College/CN #exam to file it and tag it.\n"
        "Timeline on the main menu lists files by day, week or month.\n"
        "Type @yourbot and some words in any chat to send a stored file. "
        "Turn on inline mode with /setinline in BotFather first.\n"
        "Send files while in Store mode to save them to the open folder. "
        "Files sent anywhere else go to Inbox, then to Documents, Media or Music by type.\n"
        "Open a file and tap Share to make a timed or one-time link.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(views.back_menu_rows()),
    )


async def recent_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    st = st_for(update.effective_user.id)
    store: Store = context.bot_data["store"]
    st.update(results=store.recent(RECENT_N), rtitle="Recent files", rextra=None, rpage=0, ret="results")
    await show_results(context, None, update.effective_chat.id, st)


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    store: Store = context.bot_data["store"]
    await update.message.reply_text(
        views.stats_text(store), parse_mode="HTML", reply_markup=InlineKeyboardMarkup(views.back_menu_rows())
    )


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    st = st_for(update.effective_user.id)
    st.update(pending="search", pending_data=None, rhere=None)
    st["prompt_ids"] = []
    _remember(st, await update.message.reply_text("🔍 Type part of a file name to search."))


async def trash_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    st = st_for(update.effective_user.id)
    store: Store = context.bot_data["store"]
    items = store.list_trash()
    await update.message.reply_text(views.trash_text(items), parse_mode="HTML",
                                    reply_markup=views.trash_markup(items, st))


async def rule_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/rule lists rules, /rule <pattern> <folder> adds one, /rule <pattern> removes it."""
    if not owner_only(update):
        return
    store = context.bot_data["store"]
    args = context.args or []
    if args:
        store.set_inbox_rule(args[0].lower(), " ".join(args[1:]) or None)
    rules = "\n".join(f"{pattern} → {folder}" for pattern, folder in store.inbox_rules())
    await update.message.reply_text(
        (rules or "No rules yet.") + "\n\nAdd: /rule *cn*.pdf College/CN\nRemove: /rule *cn*.pdf")
