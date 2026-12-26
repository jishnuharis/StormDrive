"""Telegram handlers: commands, callback router, text and media input."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

import views
from archive import disk_command, send_disk_report
from cards import clear_cards, show_browse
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


def fresh_state() -> dict:
    return {
        "mode": "browse", "path": "Root", "page": 0, "cpage": 0, "sort": "newest",
        "multi": False, "selected": set(), "card_msgs": [],
        "children": [], "view_ids": [], "src_ids": [], "src_folder": None,
        "pending": None, "pending_data": None, "dup": None,
        "results": [], "rtitle": "", "rextra": None, "rpage": 0,
        "rq": "", "rdays": 0, "rhere": None,
        "ret": "list", "storage": "Root", "schildren": [], "tpage": 0,
    }


def st_for(uid: int) -> dict:
    return user_state.setdefault(uid, fresh_state())


def owner_only(update: Update) -> bool:
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

async def render(ctx, query, chat_id: int, text: str, kb: InlineKeyboardMarkup) -> None:
    if query is not None:
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=kb)
            return
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            log.warning("edit failed, sending a new message: %s", exc)
    await ctx.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=kb)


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
    await render(ctx, query, chat_id, views.home_text(store), views.main_menu())


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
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
    except Exception:
        await update.message.reply_text("⚠️ This file is no longer available.")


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
    st["dup"] = None
    await update.message.reply_text("❌ Cancelled.", reply_markup=views.main_menu())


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
        "/cancel: cancel the current prompt\n\n"
        "Send files while in Store mode to save them to the open folder. "
        "Files sent anywhere else go to Inbox.\n"
        "Tap a file card and choose Share link to create a link valid for 7 days.",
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
    await update.message.reply_text("🔍 Type part of a file name to search.")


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
    if data == "pgget":
        start = st["cpage"] * PAGE_SIZE
        sent = 0
        for mid in st["view_ids"][start:start + PAGE_SIZE]:
            try:
                await context.bot.copy_message(chat_id=chat_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
                sent += 1
            except Exception:
                log.warning("could not send %s", mid)
        await query.answer(f"📤 Sent {sent} file(s).")
        return
    if data == "finfo":
        path = normalize_path(st["path"])
        text = (f"⚙️ <b>Folder options</b>\n📁 {views.esc(path)}\n"
                f"📄 Files here: {store.direct_file_count(path)}, total: {store.tree_file_count(path)}\n"
                f"📦 Size: {format_bytes(store.tree_size(path))}")
        rows = [
            [B("✏️ Rename folder", callback_data="rdir"), B("🔀 Move folder", callback_data="mvf")],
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
        await render(context, query, chat_id,
                     f"Send the new name for <b>{views.esc(rec['filename'])}</b>.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data=f"fi:{mid}")]]))
        return
    if data.startswith("del:"):
        mid = int(data[4:])
        if _trash_one(store, mid):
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
        await render(context, query, chat_id,
                     f"Send the new folder name. It will be created in {views.esc(normalize_path(st['path']))}.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
        return
    if data == "rdir":
        path = normalize_path(st["path"])
        if path == "Root":
            await query.answer("⚠️ The top folder cannot be renamed.", show_alert=True)
            return
        st.update(pending="rename_folder", pending_data=path)
        await render(context, query, chat_id, "Send the new name for this folder.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
        return
    if data == "mvf":
        st.update(mode="movefolder", src_folder=normalize_path(st["path"]), path="Root", page=0)
        await show_listing(context, query, chat_id, st)
        return
    if data == "dtree":
        path = normalize_path(st["path"])
        if path == "Root":
            await query.answer("⚠️ The top folder cannot be deleted.", show_alert=True)
            return
        ids = store.trash_folder_tree(path)
        st["path"] = parent_path(path)
        st.update(mode="browse", page=0)
        await query.answer(f"🗑 Moved {len(ids)} file(s) to Trash.", show_alert=True)
        await show_listing(context, query, chat_id, st)
        return

    if data.startswith("share:"):
        mid = int(data[6:])
        rec = store.get_file(mid)
        if rec is None:
            return
        token = store.get_or_create_share_token(mid, ttl_hours=24 * 7)
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start=f_{token}"
        await render(context, query, chat_id, views.share_text(rec, link), views.share_markup(mid))
        return
    if data.startswith("unshare:"):
        mid = int(data[8:])
        store.revoke_share_token(mid)
        await query.answer("🔒 Share link revoked.")
        await show_panel(context, query, chat_id, mid)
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
        store.hard_delete_file(mid)
        try:
            await context.bot.delete_message(ARCHIVE_CHAT_ID, mid)
        except Exception:
            pass
        await query.answer("🗑 Deleted for good.")
        await show_trash(context, query, chat_id, st)
        return
    if data == "trempty":
        ids = store.purge_trash(0)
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
        await render(context, query, chat_id,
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
        await render(ctx, query, chat_id, "🔍 Type part of a file name to search.",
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
        for mid in ids:
            try:
                await ctx.bot.copy_message(chat_id=chat_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except Exception:
                pass
        await query.answer(f"📤 Sent {len(ids)} file(s).")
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
        for mid in ids:
            _trash_one(store, mid)
        await query.answer(f"🗑 Moved {len(ids)} file(s) to Trash.")
    elif key == "ren":
        st.update(pending="bulk_rename", pending_data=ids)
        await render(ctx, query, chat_id,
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
    pending = st.get("dup")
    st["dup"] = None
    if key == "skip" or not pending:
        await render(ctx, query, chat_id, "⏭ Skipped.", InlineKeyboardMarkup(views.back_menu_rows()))
        return
    await store_media(ctx, pending["msg"], pending["folder"], force=True)
    await show_listing(ctx, query, chat_id, st)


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
        await update.message.reply_text("⚠️ That is too long (max 200 characters).")
        return

    if pending == "new_folder":
        if "/" in text:
            await update.message.reply_text("⚠️ Folder names cannot contain '/'.")
            return
        new_path = child_path(st["path"], text)
        store.create_folder(new_path)
        st.update(path=new_path, page=0, cpage=0, pending=None)
        await show_listing(context, None, chat_id, st)
        return

    if pending == "rename_file":
        mid = st.get("pending_data")
        old = store.get_file(mid)
        suffix = Path(old["filename"]).suffix if old else ""
        if suffix and classify_by_extension(text) == "other" and not text.lower().endswith(suffix.lower()):
            text += suffix
        if store.update_file(mid, filename=text):
            await update.message.reply_text(f"✅ Renamed to {text}.")
        st.update(pending=None, pending_data=None)
        await show_panel(context, None, chat_id, mid)
        return

    if pending == "rename_folder":
        old = st.get("pending_data")
        if "/" in text:
            await update.message.reply_text("⚠️ Folder names cannot contain '/'.")
            return
        new_path = child_path(parent_path(old), text)
        try:
            store.rename_folder(old, new_path)
        except ValueError as exc:
            await update.message.reply_text(str(exc))
            return
        st.update(path=new_path, pending=None, pending_data=None, page=0)
        await show_listing(context, None, chat_id, st)
        return

    if pending == "search":
        from_folder = st.get("pending_data")
        st.update(pending=None, pending_data=None, rq=text, rdays=0,
                  search_from=from_folder, rhere=from_folder)
        recs = store.search(text, folder=from_folder)
        st.update(results=recs, rtitle=f"Search: {text}", rextra=_search_extra(st), rpage=0, ret="results")
        await show_results(context, None, chat_id, st)
        return

    if pending == "bulk_rename":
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
    if st.get("pending") or st.get("dup"):
        await update.message.reply_text("⚠️ Finish the current action first, or send /cancel.")
        return
    if st["mode"] == "store":
        folder = normalize_path(st["path"])
    else:
        folder = INBOX
        context.bot_data["store"].create_folder(INBOX)
    await store_media(context, update.message, folder)


async def store_media(ctx, msg, folder: str, force: bool = False) -> None:
    store: Store = ctx.bot_data["store"]
    kind, obj = _media_of(msg)
    if kind is None:
        await msg.reply_text("⚠️ That message has no file I can store.")
        return
    unique = getattr(obj, "file_unique_id", None)
    if not force and unique:
        dups = store.find_duplicates(unique)
        if dups:
            d = dups[0]
            st = st_for(msg.from_user.id)
            st["dup"] = {"msg": msg, "folder": folder}
            await msg.reply_text(
                f"⚠️ This file is already in the archive as {d['filename']} in "
                f"{views.esc(d['folder'])}. Store another copy?",
                reply_markup=InlineKeyboardMarkup([[
                    B("📥 Store anyway", callback_data="dup:keep"), B("⏭ Skip", callback_data="dup:skip"),
                ]]),
            )
            return
    try:
        copied = await ctx.bot.copy_message(
            chat_id=ARCHIVE_CHAT_ID, from_chat_id=msg.chat.id, message_id=msg.message_id
        )
    except Exception as exc:
        await msg.reply_text(f"⚠️ Could not store that file: {exc}")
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
    elif kind == "document" and obj.thumbnail:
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
    await ctx.bot.send_message(
        chat_id=msg.chat.id,
        text=f"📥 Stored {views.esc(filename)} ({file_type}) in {views.esc(folder)}.",
        parse_mode="HTML",
    )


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
