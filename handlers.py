"""Telegram handlers: commands, callback router, text and media input."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

from telegram import InlineKeyboardButton as B, Message
from telegram import InlineKeyboardMarkup, Update
from telegram.error import BadRequest, RetryAfter
from telegram.ext import ContextTypes

import uploadq
import views
from archive import disk_command, send_backup, send_disk_report
from cards import clear_cards, make_preview, needs_preview, show_browse
from config import ARCHIVE_CHAT_ID, IST, OWNER_ID, PAGE_SIZE, RECENT_N
from media import (
    classify_by_extension,
    detect_mime,
    effective_type,
    format_bytes,
    mime_to_type,
)
from paths import child_path, normalize_path, now_ist_iso, parent_path
from store import Store

log = logging.getLogger(__name__)
INBOX = "Root/Inbox"

user_state: dict[int, dict] = {}
dup_queue: dict[int, dict] = {}  # outlives menu resets, so queued files are not lost
BATCH_GAP = 15  # seconds of quiet before uploads start a new summary
STATUS_EVERY = 3  # seconds between progress edits
COPY_ATTEMPTS = 20  # flood-limit waits allowed per file

upload_queue: deque = deque()  # (msg, folder, force, row id in uploadq)
upload_run: dict | None = None
upload_task: asyncio.Task | None = None


def fresh_state() -> dict:
    return {
        "mode": "browse", "path": "Root", "page": 0, "cpage": 0, "sort": "newest",
        "multi": False, "selected": set(), "card_msgs": [],
        "children": [], "view_ids": [], "src_ids": [], "src_folder": None,
        "pending": None, "pending_data": None,
        "results": [], "rtitle": "", "rextra": None, "rpage": 0,
        "rq": "", "rdays": 0, "rhere": None,
        "ret": "list", "storage": "Root", "schildren": [], "tpage": 0,
        "undo": None, "recents": [], "tags": [], "prompt_ids": [],
    }


def st_for(uid: int) -> dict:
    return user_state.setdefault(uid, fresh_state())


def owner_only(update: Update) -> bool:
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

async def render(ctx, query, chat_id: int, text: str, kb: InlineKeyboardMarkup) -> int | None:
    """Show a screen and return the ID of the message that holds it."""
    if query is not None:
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=kb)
            return getattr(query.message, "message_id", None)
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return getattr(query.message, "message_id", None)
            log.warning("edit failed, sending a new message: %s", exc)
    msg = await ctx.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=kb)
    return getattr(msg, "message_id", None)


async def send_prompt(ctx, query, chat_id: int, st: dict, text: str, kb: InlineKeyboardMarkup) -> None:
    """Show a text prompt and remember it, so it can be removed once answered."""
    st["prompt_ids"] = [await render(ctx, query, chat_id, text, kb)]


def _remember(st: dict, *messages) -> None:
    st.setdefault("prompt_ids", []).extend(getattr(m, "message_id", None) for m in messages)


async def clear_prompt(ctx, chat_id: int, st: dict, reply) -> None:
    """Delete the prompt, any error replies and the owner's answer."""
    _remember(st, reply)
    for mid in st.get("prompt_ids", []):
        if mid is None:
            continue
        try:
            await ctx.bot.delete_message(chat_id=chat_id, message_id=mid)
        except Exception:
            log.info("could not delete prompt message %s", mid)
    st["prompt_ids"] = []


async def show_listing(ctx, query, chat_id: int, st: dict) -> None:
    store: Store = ctx.bot_data["store"]
    st["ret"] = "list"
    if st["mode"] == "browse":
        await show_browse(ctx.bot, chat_id, store, st, query)
        return
    await clear_cards(ctx.bot, chat_id, st)
    text, kb = views.listing(store, st)
    await render(ctx, query, chat_id, text, kb)


async def show_results(ctx, query, chat_id: int, st: dict) -> None:
    store: Store = ctx.bot_data["store"]
    st["ret"] = "results"
    fresh = (store.get_file(r["message_id"]) for r in st["results"])
    st["results"] = [r for r in fresh if r and not r.get("deleted_at")]
    text, kb = views.results_view(st["rtitle"], st["results"], st, "rp", extra_top=st.get("rextra"))
    await render(ctx, query, chat_id, text, kb)


async def show_panel(ctx, query, chat_id: int, mid: int) -> None:
    store: Store = ctx.bot_data["store"]
    rec = store.get_file(mid)
    if rec is None or rec.get("deleted_at"):
        await render(ctx, query, chat_id, "⚠️ That file no longer exists.", InlineKeyboardMarkup(views.back_menu_rows()))
        return
    st = st_for(OWNER_ID)
    if st.get("ret") == "results":
        siblings = [r["message_id"] for r in st["results"]]
    else:
        siblings = st["view_ids"]
    text, kb = views.file_panel(rec, siblings)
    await render(ctx, query, chat_id, text, kb)


async def show_trash(ctx, query, chat_id: int, st: dict) -> None:
    store: Store = ctx.bot_data["store"]
    items = store.list_trash()
    await render(ctx, query, chat_id, views.trash_text(items), views.trash_markup(items, st))


async def show_storage(ctx, query, chat_id: int, st: dict) -> None:
    store: Store = ctx.bot_data["store"]
    text, kb = views.storage_text(store, st["storage"])
    st["schildren"] = store.list_subfolders(normalize_path(st["storage"]))
    await render(ctx, query, chat_id, text, kb)


async def home(ctx, query, chat_id: int) -> None:
    store: Store = ctx.bot_data["store"]
    await render(ctx, query, chat_id, views.home_text(store), views.main_menu(store.pins()))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
    if args and args[0].startswith("d_"):
        await _open_folder_share(update, context, args[0][2:])
        return
    if args and args[0].startswith("f_"):
        await _open_share(update, context, args[0][2:])
        return
    if not owner_only(update):
        await update.message.reply_text("⛔ Unauthorized.")
        return
    user_state.pop(update.effective_user.id, None)
    await home(context, None, update.effective_chat.id)


async def _open_share(update: Update, context, token: str) -> None:
    store: Store = context.bot_data["store"]
    rec = store.find_by_share_token(token)
    if rec is None:
        await update.message.reply_text("⚠️ This share link is invalid, expired, or has been revoked.")
        return
    try:
        await context.bot.copy_message(
            chat_id=update.effective_chat.id, from_chat_id=ARCHIVE_CHAT_ID, message_id=rec["message_id"]
        )
        if rec.get("share_once"):
            store.revoke_share_token(rec["message_id"])
    except Exception:
        await update.message.reply_text("⚠️ This file is no longer available.")


async def _send_files(bot, chat_id: int, ids: list[int]) -> int:
    """Copy archive messages to a chat, waiting out Telegram's flood limit."""
    sent = 0
    for mid in ids:
        for _ in range(2):
            try:
                await bot.copy_message(chat_id=chat_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
                sent += 1
                break
            except RetryAfter as exc:
                wait = exc.retry_after
                await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 1)
            except Exception:
                log.warning("could not send %s", mid)
                break
    return sent


async def _open_folder_share(update: Update, context, token: str) -> None:
    store: Store = context.bot_data["store"]
    share = store.find_folder_share(token)
    if share is None:
        await update.message.reply_text("⚠️ This share link is invalid, expired, or has been revoked.")
        return
    if share["once"]:
        store.revoke_folder_share(share["path"])
    ids = [f["message_id"] for f in store.tree_files(share["path"])]
    sent = await _send_files(context.bot, update.effective_chat.id, ids)
    await update.message.reply_text(f"📤 Sent {sent} file(s)." if sent else "📭 No files to send.")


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
        "/search: search file names\n"
        "/recent: latest files\n"
        "/stats: folder statistics\n"
        "/trash: deleted files (kept for 30 days)\n"
        "/backup: send a database backup\n"
        "/restore: reply to a backup file with this command\n"
        "/disk: disk and archive report\n"
        "/joinme: invite link for the archive group\n"
        "/backfill: fill in thumbnails and sizes for files stored by older versions\n"
        "/check: list files missing from the archive group\n"
        "/cancel: cancel the current prompt\n\n"
        "Tags and notes are on each file. Pin and share folders from Folder options.\n"
        "Send files while in Store mode to save them to the open folder. "
        "Files sent anywhere else go to Inbox.\n"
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


# ---------------------------------------------------------------------------
# Callback router
# ---------------------------------------------------------------------------

class _AnswerOnce:
    """Telegram honours one answer per button tap: keep the first, ignore the rest."""

    def __init__(self, query):
        self._query = query
        self._answered = False

    def __getattr__(self, name):
        return getattr(self._query, name)

    async def answer(self, *args, **kwargs):
        if not self._answered:
            self._answered = True
            await self._query.answer(*args, **kwargs)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = _AnswerOnce(update.callback_query)
    try:
        await _route(update, context, query)
    finally:
        await query.answer()


async def _route(update: Update, context: ContextTypes.DEFAULT_TYPE, query) -> None:
    if query.from_user.id != OWNER_ID:
        await query.answer("⛔ Unauthorized.", show_alert=True)
        return
    data = query.data or ""
    uid = query.from_user.id
    chat_id = query.message.chat.id
    st = st_for(uid)
    store: Store = context.bot_data["store"]

    if data == "noop":
        return
    undo = st.get("undo")
    st["undo"] = None  # Undo is offered only on the screen right after a delete.
    if data == "undo":
        if undo:
            for path in undo["folders"]:
                store.create_folder(path)
            for mid in undo["ids"]:
                store.restore_file(mid)
            await query.answer("↩️ Restored.")
        if st.get("ret") == "results":
            st["results"] = st["results"] + [r for r in map(store.get_file, (undo or {}).get("ids", []))
                                             if r and r["message_id"] not in
                                             {x["message_id"] for x in st["results"]}]
            await show_results(context, query, chat_id, st)
        else:
            await show_listing(context, query, chat_id, st)
        return
    if data == "menu":
        user_state.pop(uid, None)
        await home(context, query, chat_id)
        return

    if data.startswith("m:"):
        return await _main_entry(context, query, chat_id, uid, st, data[2:])
    if data.startswith("cd:"):
        idx = int(data[3:])
        if idx < len(st["children"]):
            st["path"] = child_path(st["path"], st["children"][idx])
            st.update(page=0, cpage=0)
            await show_listing(context, query, chat_id, st)
        return
    if data == "up":
        st["path"] = parent_path(st["path"])
        st.update(page=0, cpage=0)
        await show_listing(context, query, chat_id, st)
        return
    if data.startswith("pg:"):
        st["page"] = int(data[3:])
        await show_listing(context, query, chat_id, st)
        return
    if data.startswith("cp:"):
        st["cpage"] = int(data[3:])
        await show_listing(context, query, chat_id, st)
        return
    if data.startswith("sort:"):
        st.update(sort=data[5:], page=0, cpage=0)
        await show_listing(context, query, chat_id, st)
        return
    if data == "back":
        if st.get("ret") == "results":
            await show_results(context, query, chat_id, st)
        elif st.get("ret") == "trash":
            await show_trash(context, query, chat_id, st)
        else:
            await show_listing(context, query, chat_id, st)
        return
    if data == "bknow":
        count, _ = store.totals()
        await send_backup(context.bot, store, "manual",
                          f"🗄 Manual backup: {count} file(s). Reply to this file with /restore to restore it.")
        await query.answer("🗄 Backup sent to your DM.")
        return
    if data == "pgget":
        start = st["cpage"] * PAGE_SIZE
        sent = await _send_files(context.bot, chat_id, st["view_ids"][start:start + PAGE_SIZE])
        await query.answer(f"📤 Sent {sent} file(s).")
        return
    if data == "finfo":
        path = normalize_path(st["path"])
        text = (f"⚙️ <b>Folder options</b>\n📁 {views.esc(path)}\n"
                f"📄 Files here: {store.direct_file_count(path)}, total: {store.tree_file_count(path)}\n"
                f"📦 Size: {format_bytes(store.tree_size(path))}")
        rows = [
            [B("✏️ Rename folder", callback_data="rdir"), B("🔀 Move folder", callback_data="mvf")],
            [B("📌 Unpin" if path in store.pins() else "📌 Pin", callback_data="pinf"),
             B("🔗 Share folder", callback_data="fsh")],
            [B("🗑 Delete folder and contents", callback_data="dtree")],
            [B("◀ Back", callback_data="sel:back")],
            [B("🏠 Main menu", callback_data="menu")],
        ]
        await render(context, query, chat_id, text, InlineKeyboardMarkup(rows))
        return
    if data.startswith("sel:"):
        return await _selection(context, query, chat_id, st, data[4:])
    if data.startswith("mb:"):
        return await _bulk(context, query, chat_id, st, data[3:])
    if data.startswith("mbt:"):
        t = data[4:]
        n = 0
        for mid in list(st["selected"]):
            if store.update_file(mid, type=t):
                n += 1
        st.update(multi=False, selected=set())
        await query.answer(f"🏷 Set type on {n} file(s).", show_alert=False)
        await show_listing(context, query, chat_id, st)
        return

    if data.startswith("fi:"):
        await show_panel(context, query, chat_id, int(data[3:]))
        return
    if data.startswith("get:"):
        mid = int(data[4:])
        try:
            await context.bot.copy_message(chat_id=chat_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            await query.answer("📤 Sent.")
        except Exception as exc:
            await query.answer(f"⚠️ Could not send: {exc}"[:190], show_alert=True)
        return
    if data.startswith("fav:"):
        _, mid, val = data.split(":")
        store.update_file(int(mid), favourite=val == "1")
        await show_panel(context, query, chat_id, int(mid))
        return
    if data.startswith("typ:"):
        mid = int(data[4:])
        await render(context, query, chat_id, "🏷 Choose a type for this file.",
                     views.type_menu(f"st:{mid}", extra_cb=f"fi:{mid}"))
        return
    if data.startswith("st:"):
        _, mid, t = data.split(":")
        store.update_file(int(mid), type=t)
        await show_panel(context, query, chat_id, int(mid))
        return
    if data.startswith("ren:"):
        mid = int(data[4:])
        rec = store.get_file(mid)
        if rec is None:
            return
        st.update(pending="rename_file", pending_data=mid)
        await send_prompt(context, query, chat_id, st,
                     f"Send the new name for <b>{views.esc(rec['filename'])}</b>.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data=f"fi:{mid}")]]))
        return
    if data.startswith("del:"):
        mid = int(data[4:])
        if _trash_one(store, mid):
            st["undo"] = {"ids": [mid], "folders": []}
            await query.answer("🗑 Moved to Trash.")
        if st["mode"] == "browse" and st.get("ret") == "results":
            await show_results(context, query, chat_id, st)
        else:
            await show_listing(context, query, chat_id, st)
        return
    if data.startswith("cpy:") or data.startswith("mov:"):
        mid = int(data[4:])
        rec = store.get_file(mid)
        if rec is None:
            return
        st.update(mode="copy" if data.startswith("cpy:") else "move", src_ids=[mid],
                  path=normalize_path(rec["folder"]), page=0, multi=False)
        await show_listing(context, query, chat_id, st)
        return
    if data == "act:here":
        return await _act_here(context, query, chat_id, st)
    if data == "stoh":
        st["pending"] = None
        await query.answer("📨 Send files now.")
        return
    if data == "newf":
        st.update(pending="new_folder", pending_data=None)
        await send_prompt(context, query, chat_id, st,
                     f"Send the new folder name. It will be created in {views.esc(normalize_path(st['path']))}.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
        return
    if data == "rdir":
        path = normalize_path(st["path"])
        if path == "Root":
            await query.answer("⚠️ The top folder cannot be renamed.", show_alert=True)
            return
        st.update(pending="rename_folder", pending_data=path)
        await send_prompt(context, query, chat_id, st, "Send the new name for this folder.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
        return
    if data == "mvf":
        st.update(mode="movefolder", src_folder=normalize_path(st["path"]), path="Root", page=0)
        await show_listing(context, query, chat_id, st)
        return
    if data in ("dtree", "dtreey"):
        path = normalize_path(st["path"])
        if path == "Root":
            await query.answer("⚠️ The top folder cannot be deleted.", show_alert=True)
            return
        if data == "dtree":
            await render(context, query, chat_id,
                         f"🗑 Delete <b>{views.esc(path)}</b> and everything in it?\n"
                         f"📄 {store.tree_file_count(path)} file(s) will move to Trash.",
                         views.confirm_markup("dtreey", "sel:back"))
            return
        folders = [p for p in store.all_folder_paths() if p == path or p.startswith(path + "/")]
        ids = store.trash_folder_tree(path)
        st["undo"] = {"ids": ids, "folders": folders}
        st["path"] = parent_path(path)
        st.update(mode="browse", page=0)
        await query.answer(f"🗑 Moved {len(ids)} file(s) to Trash.", show_alert=True)
        await show_listing(context, query, chat_id, st)
        return

    if data.startswith(("share:", "mk:", "unshare:")):
        parts = data.split(":")
        mid = int(parts[1])
        rec = store.get_file(mid)
        if rec is None:
            return
        if parts[0] == "unshare":
            store.revoke_share_token(mid)
            await query.answer("🔒 Share link revoked.")
            await show_panel(context, query, chat_id, mid)
            return
        if parts[0] == "mk":
            store.create_share(mid, int(parts[2]), once=parts[3] == "1")
            rec = store.get_file(mid)
        if not store.find_by_share_token(rec.get("share_token")):
            await render(context, query, chat_id, "🔗 How long should the link work?",
                         views.expiry_markup(f"mk:{mid}", f"fi:{mid}"))
            return
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start=f_{rec['share_token']}"
        await render(context, query, chat_id,
                     views.share_text(rec["filename"], link, rec["share_expires_at"], bool(rec.get("share_once"))),
                     views.share_markup(f"unshare:{mid}", f"fi:{mid}"))
        return

    if data == "fsh" or data.startswith(("fsmk:", "fsrm")):
        path = normalize_path(st["path"])
        if path == "Root":
            return
        if data == "fsrm":
            store.revoke_folder_share(path)
            await query.answer("🔒 Share link revoked.")
            await show_listing(context, query, chat_id, st)
            return
        if data.startswith("fsmk:"):
            _, hours, once = data.split(":")
            store.create_folder_share(path, int(hours), once == "1")
        share = store.get_folder_share(path)
        if share is None:
            await render(context, query, chat_id,
                         f"🔗 Share all {store.tree_file_count(path)} file(s) in {views.esc(path)}, "
                         "including files added later. How long should the link work?",
                         views.expiry_markup("fsmk", "finfo"))
            return
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start=d_{share['token']}"
        await render(context, query, chat_id,
                     views.share_text(path, link, share["expires_at"], bool(share["once"]),
                                      "every file in this folder"),
                     views.share_markup("fsrm", "finfo"))
        return

    if data == "pinf":
        path = normalize_path(st["path"])
        if path != "Root":
            pinned = store.toggle_pin(path)
            await query.answer("📌 Pinned to the main menu." if pinned else "📌 Unpinned.")
            await show_listing(context, query, chat_id, st)
        return
    if data.startswith("pin:"):
        pins, idx = store.pins(), int(data[4:])
        if idx < len(pins):
            st.update(mode="browse", path=pins[idx], page=0, cpage=0, multi=False, selected=set(), pending=None)
            await show_listing(context, query, chat_id, st)
        return
    if data.startswith("rf:"):
        idx = int(data[3:])
        if idx < len(st["recents"]):
            st.update(path=st["recents"][idx], page=0)
            await show_listing(context, query, chat_id, st)
        return
    if data.startswith("of:"):
        rec = store.get_file(int(data[3:]))
        if rec is None or rec.get("deleted_at"):
            return
        path = normalize_path(rec["folder"])
        files = views.favourites_first(store.list_files(path, sort=st["sort"]), st["sort"])
        at = [f["message_id"] for f in files].index(rec["message_id"])
        st.update(mode="browse", path=path, page=0, cpage=at // PAGE_SIZE, multi=False,
                  selected=set(), pending=None)
        await show_listing(context, query, chat_id, st)
        return
    if data.startswith(("tag:", "note:")):
        kind, mid = data.split(":")
        rec = store.get_file(int(mid))
        if rec is None:
            return
        st.update(pending=f"set_{kind}", pending_data=int(mid))
        ask = ("🔖 Send tags separated by commas, for example college, receipts."
               if kind == "tag" else "📝 Send a note for this file.")
        await send_prompt(context, query, chat_id, st, f"{ask}\nSend - to clear.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data=f"fi:{mid}")]]))
        return
    if data.startswith("tg:"):
        idx = int(data[3:])
        if idx < len(st["tags"]):
            tag = st["tags"][idx]
            st.update(results=store.files_with_tag(tag), rtitle=f"Tag: #{tag}",
                      rextra=[[B("◀ Back to tags", callback_data="m:tags")]], rpage=0, ret="results")
            await show_results(context, query, chat_id, st)
        return
    if data == "dclean":
        extras = [f["message_id"] for g in store.duplicate_groups() for f in g[1:]]
        for mid in extras:
            _trash_one(store, mid)
        st.update(undo={"ids": extras, "folders": []}, ret="results", results=[],
                  rtitle="Duplicates cleaned", rextra=None, rpage=0)
        await query.answer(f"🧹 Moved {len(extras)} copy(ies) to Trash.")
        await show_results(context, query, chat_id, st)
        return

    if data.startswith("dup:"):
        return await _duplicate_choice(context, query, chat_id, st, data[4:])

    if data.startswith("trs:"):
        store.restore_file(int(data[4:]))
        await query.answer("♻️ Restored.")
        await show_trash(context, query, chat_id, st)
        return
    if data.startswith("trd:"):
        mid = int(data[4:])
        rec = store.get_file(mid)
        if rec and rec.get("deleted_at"):
            await render(context, query, chat_id,
                         f"🗑 Delete <b>{views.esc(rec['filename'])}</b> for good? This cannot be undone.",
                         views.confirm_markup(f"trdy:{mid}", "tp:0"))
        return
    if data.startswith("trdy:"):
        mid = int(data[5:])
        rec = store.get_file(mid)
        if not rec or not rec.get("deleted_at"):
            return
        store.hard_delete_file(mid)
        try:
            await context.bot.delete_message(ARCHIVE_CHAT_ID, mid)
        except Exception:
            pass
        await query.answer("🗑 Deleted for good.")
        await show_trash(context, query, chat_id, st)
        return
    if data == "trempty":
        await render(context, query, chat_id,
                     f"🗑 Delete all {len(store.list_trash())} file(s) in Trash for good? This cannot be undone.",
                     views.confirm_markup("trempty_yes", "tp:0"))
        return
    if data == "trempty_yes":
        ids = store.purge_trash(-1)  # everything, including this very second
        for mid in ids:
            try:
                await context.bot.delete_message(ARCHIVE_CHAT_ID, mid)
            except Exception:
                pass
        await query.answer(f"🗑 Deleted {len(ids)} file(s) for good.")
        await show_trash(context, query, chat_id, st)
        return
    if data.startswith("tp:"):
        st["tpage"] = int(data[3:])
        await show_trash(context, query, chat_id, st)
        return

    if data.startswith("rp:"):
        st["rpage"] = int(data[3:])
        await show_results(context, query, chat_id, st)
        return
    if data.startswith("sn:"):
        st["rdays"] = int(data[3:])
        await _rerun_search(context, query, chat_id, st)
        return
    if data.startswith("sa:"):
        st["rhere"] = st.get("search_from") if data == "sa:here" else None
        await _rerun_search(context, query, chat_id, st)
        return
    if data == "sh:here":
        st.update(pending="search", pending_data=normalize_path(st["path"]))
        await send_prompt(context, query, chat_id, st,
                     f"Type part of a file name to search in {views.esc(normalize_path(st['path']))}.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
        return
    if data.startswith("bt:"):
        t = data[3:]
        recs = [r for r in store.all_files() if effective_type(r) == t]
        recs.sort(key=lambda r: r.get("stored_at") or "", reverse=True)
        st.update(results=recs, rtitle=f"Files of type {t}",
                  rextra=[[B("◀ Back to types", callback_data="m:bytype")]], rpage=0, ret="results")
        await show_results(context, query, chat_id, st)
        return

    if data.startswith("sc:"):
        idx = int(data[3:])
        if idx < len(st["schildren"]):
            st["storage"] = child_path(st["storage"], st["schildren"][idx])
        await show_storage(context, query, chat_id, st)
        return
    if data == "scup":
        st["storage"] = parent_path(st["storage"])
        await show_storage(context, query, chat_id, st)
        return

    if data.startswith("bd:"):  # reserved for future buttons
        return
    log.warning("unhandled callback: %s", data)


async def _main_entry(ctx, query, chat_id, uid, st, key) -> None:
    store: Store = ctx.bot_data["store"]
    if key in ("browse", "store", "rename", "delete"):
        st.update(mode=key, path="Root", page=0, cpage=0, multi=False, selected=set(),
                  src_ids=[], pending=None, ret="list")
        await show_listing(ctx, query, chat_id, st)
    elif key == "inbox":
        store.create_folder(INBOX)
        st.update(mode="browse", path=INBOX, page=0, cpage=0, multi=False, selected=set(), pending=None)
        await show_listing(ctx, query, chat_id, st)
    elif key == "recent":
        st.update(results=store.recent(RECENT_N), rtitle="Recent files", rextra=None, rpage=0, ret="results")
        await show_results(ctx, query, chat_id, st)
    elif key == "favs":
        st.update(results=store.favourites(), rtitle="Favourites", rextra=None, rpage=0, ret="results")
        await show_results(ctx, query, chat_id, st)
    elif key == "search":
        st.update(pending="search", pending_data=None, rhere=None)
        await send_prompt(ctx, query, chat_id, st, "🔍 Type part of a file name to search.",
                     InlineKeyboardMarkup(views.back_menu_rows()))
    elif key == "bytype":
        text, kb = views.bytype_menu()
        await render(ctx, query, chat_id, text, kb)
    elif key == "trash":
        st.update(ret="trash", tpage=0)
        await show_trash(ctx, query, chat_id, st)
    elif key == "stats":
        await render(ctx, query, chat_id, views.stats_text(store),
                     InlineKeyboardMarkup(views.back_menu_rows()))
    elif key == "storage":
        st.update(storage="Root")
        await show_storage(ctx, query, chat_id, st)
    elif key == "tags":
        counts = store.tag_counts()
        st["tags"] = [t for t, _ in counts][:40]
        rows = [[B(f"🔖 {t} ({n})"[:60], callback_data=f"tg:{i}")] for i, (t, n) in enumerate(counts[:40])]
        text = "🔖 <b>Tags</b>\n" + ("Choose a tag." if counts else "No tags yet. Open a file and tap Tags.")
        await render(ctx, query, chat_id, text, InlineKeyboardMarkup(rows + views.back_menu_rows()))
    elif key == "dupes":
        groups = store.duplicate_groups()
        extras = sum(len(g) - 1 for g in groups)
        lines = ["🧹 <b>Duplicates</b>"]
        if not groups:
            lines.append("No duplicates found.")
        for g in groups[:10]:
            lines.append(f"\n✅ Keep: {views.esc(g[0]['filename'][:60])} ({views.esc(g[0]['folder'][:60])})")
            lines += [f"🗑 {views.esc(f['filename'][:60])} ({views.esc(f['folder'][:60])})" for f in g[1:4]]
            if len(g) > 4:
                lines.append(f"...and {len(g) - 4} more copies")
        if len(groups) > 10:
            lines.append(f"\n...and {len(groups) - 10} more groups")
        rows = []
        if extras:
            lines.append("\nCopies you made on purpose are included.")
            rows.append([B(f"🧹 Trash {extras} extra copy(ies)", callback_data="dclean")])
        text = "\n".join(lines)
        if len(text) > 4000:
            text = f"🧹 <b>Duplicates</b>\n{len(groups)} group(s), {extras} extra copy(ies)."
        await render(ctx, query, chat_id, text, InlineKeyboardMarkup(rows + views.back_menu_rows()))
    elif key == "disk":
        await send_disk_report(query.message, ctx)


def _trash_one(store: Store, mid: int) -> bool:
    rec = store.get_file(mid)
    if rec is None or rec.get("deleted_at"):
        return False
    store.trash_file(mid)
    return True


def _search_extra(st: dict) -> list[list[B]]:
    rows = [[B("🕐 Any time", callback_data="sn:0"), B("📅 Last 7 days", callback_data="sn:7"),
             B("🗓 Last 30 days", callback_data="sn:30")]]
    if st.get("rhere"):
        rows.append([B("🌐 All folders", callback_data="sa:all")])
    elif st.get("search_from"):
        rows.append([B("📁 This folder only", callback_data="sa:here")])
    return rows


async def _rerun_search(ctx, query, chat_id, st) -> None:
    store: Store = ctx.bot_data["store"]
    since = None
    if st.get("rdays"):
        since = (datetime.now(IST) - timedelta(days=st["rdays"])).isoformat(timespec="seconds")
    recs = store.search(st["rq"], folder=st.get("rhere"), since=since)
    st.update(results=recs, rtitle=f"Search: {st['rq']}", rextra=_search_extra(st), rpage=0, ret="results")
    await show_results(ctx, query, chat_id, st)


async def _selection(ctx, query, chat_id, st, key) -> None:
    store: Store = ctx.bot_data["store"]
    if key == "on":
        st.update(multi=True, selected=set(), page=0)
        await show_listing(ctx, query, chat_id, st)
    elif key == "off":
        st.update(multi=False, selected=set())
        await show_listing(ctx, query, chat_id, st)
    elif key == "done":
        if not st["selected"]:
            await query.answer("☑️ Select at least one file first.", show_alert=True)
            return
        recs = [store.get_file(m) for m in st["selected"]]
        recs = [r for r in recs if r]
        text, kb = views.multi_panel(recs)
        await render(ctx, query, chat_id, text, kb)
    elif key == "all":
        start = st["cpage"] * PAGE_SIZE
        page_ids = set(st["view_ids"][start:start + PAGE_SIZE])
        if page_ids <= st["selected"]:
            st["selected"] -= page_ids
        else:
            st["selected"] |= page_ids
        await show_listing(ctx, query, chat_id, st)
    elif key == "back":
        await show_listing(ctx, query, chat_id, st)
    else:
        mid = int(key)
        if mid in st["selected"]:
            st["selected"].discard(mid)
        else:
            st["selected"].add(mid)
        await show_listing(ctx, query, chat_id, st)


async def _bulk(ctx, query, chat_id, st, key) -> None:
    store: Store = ctx.bot_data["store"]
    ids = list(st["selected"])
    if not ids:
        await query.answer("⚠️ Nothing selected.", show_alert=True)
        return
    if key == "get":
        sent = await _send_files(ctx.bot, chat_id, ids)
        await query.answer(f"📤 Sent {sent} file(s).")
    elif key == "fav":
        for mid in ids:
            store.update_file(mid, favourite=True)
        await query.answer("⭐ Marked as favourites.")
    elif key in ("copy", "move"):
        st.update(mode=key, src_ids=ids, path="Root", page=0, multi=False)
        st["selected"] = set()
        await show_listing(ctx, query, chat_id, st)
        return
    elif key == "del":
        st["undo"] = {"ids": [mid for mid in ids if _trash_one(store, mid)], "folders": []}
        await query.answer(f"🗑 Moved {len(ids)} file(s) to Trash.")
    elif key == "tag":
        st.update(pending="bulk_tag", pending_data=ids)
        await send_prompt(ctx, query, chat_id, st, "🔖 Send tags to add, separated by commas.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data="sel:back")]]))
        return
    elif key == "ren":
        st.update(pending="bulk_rename", pending_data=ids)
        await send_prompt(ctx, query, chat_id, st,
                     "Send a pattern for the new names. Use {n} for the number, "
                     "for example Trip {n}. Extensions are kept.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data="sel:back")]]))
        return
    elif key == "type":
        await render(ctx, query, chat_id, "🏷 Choose a type for the selected files.",
                     views.type_menu("mbt", extra_cb="sel:back"))
        return
    st.update(multi=False, selected=set())
    await show_listing(ctx, query, chat_id, st)


async def _act_here(ctx, query, chat_id, st) -> None:
    store: Store = ctx.bot_data["store"]
    dest = normalize_path(st["path"])
    mode = st["mode"]
    if mode in ("move", "copy"):
        store.touch_folder(dest)
    if mode == "move":
        moved = store.move_files(st["src_ids"], dest)
        await query.answer(f"🔀 Moved {moved} file(s).")
    elif mode == "copy":
        copied = 0
        for mid in st["src_ids"]:
            rec = store.get_file(mid)
            if rec is None or rec.get("deleted_at"):
                continue
            try:
                new = await ctx.bot.copy_message(chat_id=ARCHIVE_CHAT_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except Exception:
                continue
            clone = dict(rec)
            clone.update(
                message_id=new.message_id, folder=dest, favourite=False, share_token=None,
                share_expires_at=None, deleted_at=None, trash_origin=None, stored_at=now_ist_iso(),
                filename=store.unique_name(dest, rec["type"], rec["filename"]),
            )
            store.add_file(clone)
            copied += 1
        await query.answer(f"📋 Copied {copied} file(s).")
    elif mode == "movefolder":
        try:
            _, new_full = store.move_folder(st.get("src_folder"), dest)
        except ValueError as exc:
            await query.answer(str(exc)[:190], show_alert=True)
            return
        st.update(path=new_full)
        await query.answer("📁 Folder moved.")
    st.update(mode="browse", path=st["path"] if mode == "movefolder" else dest,
              src_ids=[], src_folder=None, page=0, cpage=0)
    await show_listing(ctx, query, chat_id, st)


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


async def _upsert(bot, chat_id: int, message_id: int | None, text: str, kb=None) -> int:
    """Edit a running status message, or send it if that is not possible."""
    if message_id is not None:
        try:
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id,
                                        parse_mode="HTML", reply_markup=kb)
            return message_id
        except RetryAfter:
            return message_id  # the next file's edit carries the newer count
        except Exception as exc:
            log.info("status could not be edited: %s", exc)
    msg = await bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=kb)
    return msg.message_id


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


# ---------------------------------------------------------------------------
# Text input
# ---------------------------------------------------------------------------

async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not owner_only(update):
        return
    uid = update.effective_user.id
    st = st_for(uid)
    store: Store = context.bot_data["store"]
    text = (update.message.text or "").strip()
    chat_id = update.effective_chat.id
    pending = st.get("pending")
    if not pending:
        await update.message.reply_text("💡 Use /menu to open the menu, or send files in Store mode.")
        return
    if not text:
        await update.message.reply_text("💬 Send some text, or /cancel.")
        return
    if len(text) > 200:
        _remember(st, update.message, await update.message.reply_text("⚠️ That is too long (max 200 characters)."))
        return

    if pending == "new_folder":
        if "/" in text:
            _remember(st, update.message, await update.message.reply_text("⚠️ Folder names cannot contain '/'."))
            return
        new_path = child_path(st["path"], text)
        store.create_folder(new_path)
        await clear_prompt(context, chat_id, st, update.message)
        await clear_cards(context.bot, chat_id, st)
        st.update(path=new_path, page=0, cpage=0, pending=None)
        await show_listing(context, None, chat_id, st)
        return

    if pending == "rename_file":
        mid = st.get("pending_data")
        old = store.get_file(mid)
        suffix = Path(old["filename"]).suffix if old else ""
        if suffix and classify_by_extension(text) == "other" and not text.lower().endswith(suffix.lower()):
            text += suffix
        await clear_prompt(context, chat_id, st, update.message)
        if store.update_file(mid, filename=text):
            await update.message.reply_text(f"✅ Renamed to {text}.")
        st.update(pending=None, pending_data=None)
        await show_panel(context, None, chat_id, mid)
        return

    if pending in ("set_tag", "set_note"):
        mid = st.get("pending_data")
        await clear_prompt(context, chat_id, st, update.message)
        value = "" if text == "-" else text
        if pending == "set_tag":
            store.set_tags(mid, value.split(","))
        else:
            store.update_file(mid, note=value or None)
        st.update(pending=None, pending_data=None)
        await show_panel(context, None, chat_id, mid)
        return

    if pending == "bulk_tag":
        await clear_prompt(context, chat_id, st, update.message)
        await clear_cards(context.bot, chat_id, st)
        ids = st.get("pending_data") or []
        for mid in ids:
            rec = store.get_file(mid)
            if rec:
                store.set_tags(mid, (rec.get("tags") or "").split(",") + text.split(","))
        st.update(pending=None, pending_data=None, multi=False, selected=set())
        await update.message.reply_text(f"✅ Tagged {len(ids)} file(s).")
        await show_listing(context, None, chat_id, st)
        return

    if pending == "rename_folder":
        old = st.get("pending_data")
        if "/" in text:
            _remember(st, update.message, await update.message.reply_text("⚠️ Folder names cannot contain '/'."))
            return
        new_path = child_path(parent_path(old), text)
        try:
            store.rename_folder(old, new_path)
        except ValueError as exc:
            _remember(st, update.message, await update.message.reply_text(str(exc)))
            return
        await clear_prompt(context, chat_id, st, update.message)
        await clear_cards(context.bot, chat_id, st)
        st.update(path=new_path, pending=None, pending_data=None, page=0)
        await show_listing(context, None, chat_id, st)
        return

    if pending == "search":
        await clear_prompt(context, chat_id, st, update.message)
        from_folder = st.get("pending_data")
        st.update(pending=None, pending_data=None, rq=text, rdays=0,
                  search_from=from_folder, rhere=from_folder)
        recs = store.search(text, folder=from_folder)
        st.update(results=recs, rtitle=f"Search: {text}", rextra=_search_extra(st), rpage=0, ret="results")
        await show_results(context, None, chat_id, st)
        return

    if pending == "bulk_rename":
        await clear_prompt(context, chat_id, st, update.message)
        await clear_cards(context.bot, chat_id, st)
        ids = st.get("pending_data") or []
        recs = [store.get_file(m) for m in ids]
        recs = sorted([r for r in recs if r], key=lambda r: r.get("stored_at") or "")
        if "{n}" not in text:
            text = text + " {n}"
        for i, rec in enumerate(recs, start=1):
            new_name = text.replace("{n}", str(i))
            suffix = Path(rec["filename"]).suffix
            if suffix and not new_name.lower().endswith(suffix.lower()):
                new_name += suffix
            store.update_file(rec["message_id"], filename=new_name)
        st.update(pending=None, pending_data=None, multi=False, selected=set())
        await update.message.reply_text(f"✅ Renamed {len(recs)} file(s).")
        await show_listing(context, None, chat_id, st)
        return

    st["pending"] = None


# ---------------------------------------------------------------------------
# Media input
# ---------------------------------------------------------------------------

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
    unique = getattr(obj, "file_unique_id", None)
    if not force and unique:
        dups = store.find_duplicates(unique)
        if dups:
            if run is not None:
                run["dups"] += 1
            await _queue_duplicate(ctx, msg, folder, dups[0])
            return
    try:
        copied = await _copy_to_archive(ctx, msg, run)
    except Exception as exc:
        log.warning("could not store a file: %s", exc)
        if run is None:
            await msg.reply_text(f"⚠️ Could not store that file: {exc}")
        else:
            run["failed"].append(_name_of(msg))
        return

    file_type = kind
    filename = (msg.caption or "").strip() or getattr(obj, "file_name", None)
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

    thumb = None
    duration = None
    if kind == "video":
        duration = obj.duration
        thumb = obj.thumbnail.file_id if obj.thumbnail else None
    elif kind in ("document", "audio") and obj.thumbnail:
        thumb = obj.thumbnail.file_id
    elif kind == "photo":
        thumb = obj.file_id

    rec = {
        "message_id": copied.message_id,
        "filename": filename,
        "folder": folder,
        "type": file_type,
        "stored_at": now_ist_iso(),
        "file_size": getattr(obj, "file_size", None),
        "favourite": False,
        "duration": duration,
        "thumb_file_id": thumb,
        "file_unique_id": unique,
    }
    store.add_file(rec)
    if needs_preview(rec):
        await make_preview(ctx.bot, rec, obj.file_id)
    if folder != INBOX:
        store.touch_folder(folder)
    if run is not None:
        run["stored"] += 1
        run["folders"].add(folder)
        run["last"] = f"{views.esc(filename)} ({file_type})"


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


def build_handlers():
    from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, filters

    stormfilter = (
        filters.Document.ALL | filters.PHOTO | filters.VIDEO | filters.AUDIO
        | filters.VOICE | filters.Sticker.ALL
    ) & ~filters.COMMAND
    return [
        CommandHandler("start", start_command),
        CommandHandler("menu", menu_command),
        CommandHandler("cancel", cancel_command),
        CommandHandler("help", help_command),
        CommandHandler("recent", recent_command),
        CommandHandler("stats", stats_command),
        CommandHandler("search", search_command),
        CommandHandler("trash", trash_command),
        CommandHandler("disk", disk_command),
        CallbackQueryHandler(on_callback),
        MessageHandler(stormfilter, on_media),
        MessageHandler(filters.TEXT & ~filters.COMMAND, on_text),
    ]
