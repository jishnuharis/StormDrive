"""Inline button presses."""

from __future__ import annotations

from errors import friendly
from dbthread import db

import logging
from typing import Awaitable, Callable

import views
import services
from actions import _act_here, _bulk, _rerun_search, _selection, _trash_one
from archive import send_backup, send_disk_report
from parts import copy_file
from config import ARCHIVE_CHAT_ID, OWNER_ID, PAGE_SIZE, RECENT_N
from media import effective_type, format_bytes
from paths import child_path, normalize_path, parent_path
from screens import (
    home,
    show_listing,
    show_panel,
    show_results,
    show_storage,
    show_timeline,
    show_timeline_menu,
    show_trash,
)
from session import INBOX, render, send_prompt, st_for, user_state
from sharing import _send_files
from store import Store
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from uploads import _duplicate_choice

log = logging.getLogger(__name__)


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


Handler = Callable[..., Awaitable[None]]
_ROUTES: dict[str, Handler] = {}


def _on(*keys: str) -> Callable[[Handler], Handler]:
    """Register a handler for callback data whose part before the first ":" is one of ``keys``."""
    def add(handler: Handler) -> Handler:
        for key in keys:
            _ROUTES[key] = handler
        return handler
    return add


async def _route(update: Update, context: ContextTypes.DEFAULT_TYPE, query) -> None:
    if query.from_user.id != OWNER_ID:
        await query.answer("⛔ Unauthorized.", show_alert=True)
        return
    data = query.data or ""
    if data == "noop":
        return
    uid = query.from_user.id
    st = st_for(uid)
    st["pending"] = None  # any button press abandons the open prompt
    # Undo is offered only on the screen right after a delete.
    st["last_undo"], st["undo"] = st.get("undo"), None
    handler = _ROUTES.get(data.split(":", 1)[0])
    if handler is None:
        log.warning("unhandled callback: %s", data)
        return
    await handler(context, query, query.message.chat.id, uid, st, data)


@_on("undo")
async def _cb_undo(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    undo = st.pop("last_undo", None)
    if undo:
        for path in undo["folders"]:
            await db(store.create_folder, path)
        for mid in undo["ids"]:
            await db(services.restore_one, store, mid)
        await query.answer("↩️ Restored.")
    if st.get("ret") == "results":
        fresh = [await db(store.get_file, mid) for mid in (undo or {}).get("ids", [])]
        st["results"] = st["results"] + [r for r in fresh
                                         if r and r["message_id"] not in
                                         {x["message_id"] for x in st["results"]}]
        await show_results(context, query, chat_id, st)
    else:
        await show_listing(context, query, chat_id, st)
    return


@_on("menu")
async def _cb_menu(context, query, chat_id, uid, st, data) -> None:
    user_state.pop(uid, None)
    await home(context, query, chat_id)
    return


@_on("m")
async def _cb_m(context, query, chat_id, uid, st, data) -> None:
    return await _main_entry(context, query, chat_id, uid, st, data[2:])


@_on("cd")
async def _cb_cd(context, query, chat_id, uid, st, data) -> None:
    idx = int(data[3:])
    if idx < len(st["children"]):
        st["path"] = child_path(st["path"], st["children"][idx])
        st.update(page=0, cpage=0)
        await show_listing(context, query, chat_id, st)
    return


@_on("up")
async def _cb_up(context, query, chat_id, uid, st, data) -> None:
    st["path"] = parent_path(st["path"])
    st.update(page=0, cpage=0)
    await show_listing(context, query, chat_id, st)
    return


@_on("pg")
async def _cb_pg(context, query, chat_id, uid, st, data) -> None:
    st["page"] = int(data[3:])
    await show_listing(context, query, chat_id, st)
    return


@_on("cp")
async def _cb_cp(context, query, chat_id, uid, st, data) -> None:
    st["cpage"] = int(data[3:])
    await show_listing(context, query, chat_id, st)
    return


@_on("sort")
async def _cb_sort(context, query, chat_id, uid, st, data) -> None:
    st.update(sort=data[5:], page=0, cpage=0)
    await show_listing(context, query, chat_id, st)
    return


@_on("back")
async def _cb_back(context, query, chat_id, uid, st, data) -> None:
    if st.get("ret") == "results":
        await show_results(context, query, chat_id, st)
    elif st.get("ret") == "trash":
        await show_trash(context, query, chat_id, st)
    else:
        await show_listing(context, query, chat_id, st)
    return


@_on("bknow")
async def _cb_bknow(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    count, _ = await db(store.totals)
    await send_backup(context.bot, store, "manual",
                      f"🗄 Manual backup: {count} file(s). Reply to this file with /restore to restore it.")
    await query.answer("🗄 Backup sent to your DM.")
    return


@_on("pgget")
async def _cb_pgget(context, query, chat_id, uid, st, data) -> None:
    start = st["cpage"] * PAGE_SIZE
    sent = await _send_files(context.bot, context.bot_data["store"], chat_id, st["view_ids"][start:start + PAGE_SIZE])
    await query.answer(f"📤 Sent {sent} file(s).")
    return


@_on("finfo")
async def _cb_finfo(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    path = normalize_path(st["path"])
    text = (f"⚙️ <b>Folder options</b>\n📁 {views.esc(path)}\n"
            f"📄 Files here: {await db(store.direct_file_count, path)}, total: {await db(store.tree_file_count, path)}\n"
            f"📦 Size: {format_bytes(await db(store.tree_size, path))}")
    rows = [
        [B("✏️ Rename folder", callback_data="rdir"), B("🔀 Move folder", callback_data="mvf")],
        [B("📌 Unpin" if path in await db(store.pins) else "📌 Pin", callback_data="pinf"),
         B("🔗 Share folder", callback_data="fsh")],
        [B("🗑 Delete folder and contents", callback_data="dtree")],
        [B("◀ Back", callback_data="sel:back")],
        [B("🏠 Main menu", callback_data="menu")],
    ]
    await render(context, query, chat_id, text, InlineKeyboardMarkup(rows))
    return


@_on("sel")
async def _cb_sel(context, query, chat_id, uid, st, data) -> None:
    return await _selection(context, query, chat_id, st, data[4:])


@_on("mb")
async def _cb_mb(context, query, chat_id, uid, st, data) -> None:
    return await _bulk(context, query, chat_id, st, data[3:])


@_on("mbt")
async def _cb_mbt(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    t = data[4:]
    n = 0
    for mid in list(st["selected"]):
        if await db(store.update_file, mid, type=t):
            n += 1
    st.update(multi=False, selected=set())
    await query.answer(f"🏷 Set type on {n} file(s).", show_alert=False)
    await show_listing(context, query, chat_id, st)
    return


@_on("fi")
async def _cb_fi(context, query, chat_id, uid, st, data) -> None:
    await show_panel(context, query, chat_id, int(data[3:]))
    return


@_on("get")
async def _cb_get(context, query, chat_id, uid, st, data) -> None:
    mid = int(data[4:])
    try:
        await copy_file(context.bot, context.bot_data["store"], chat_id, mid)
        await query.answer("📤 Sent.")
    except Exception as exc:
        log.warning("could not send %s", mid, exc_info=True)
        await query.answer(f"⚠️ Could not send. {friendly(exc)}"[:190], show_alert=True)
    return


@_on("fav")
async def _cb_fav(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    _, mid, val = data.split(":")
    await db(store.update_file, int(mid), favourite=val == "1")
    await show_panel(context, query, chat_id, int(mid))
    return


@_on("typ")
async def _cb_typ(context, query, chat_id, uid, st, data) -> None:
    mid = int(data[4:])
    await render(context, query, chat_id, "🏷 Choose a type for this file.",
                 views.type_menu(f"st:{mid}", extra_cb=f"fi:{mid}"))
    return


@_on("st")
async def _cb_st(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    _, mid, t = data.split(":")
    await db(store.update_file, int(mid), type=t)
    await show_panel(context, query, chat_id, int(mid))
    return


@_on("ren")
async def _cb_ren(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    mid = int(data[4:])
    rec = await db(store.get_file, mid)
    if rec is None:
        return
    st.update(pending="rename_file", pending_data=mid)
    await send_prompt(context, query, chat_id, st,
                 f"Send the new name for <b>{views.esc(rec['filename'])}</b>.",
                 InlineKeyboardMarkup([[B("❌ Cancel", callback_data=f"fi:{mid}")]]))
    return


@_on("delq")
async def _cb_delq(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    mid = int(data[5:])
    rec = await db(store.get_file, mid)
    if rec is None or rec.get("deleted_at"):
        return
    await render(context, query, chat_id, f"🗑 Move <b>{views.esc(rec['filename'])}</b> to Trash?",
                 views.confirm_markup(f"del:{mid}", "back"))


@_on("del")
async def _cb_del(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    mid = int(data[4:])
    if await _trash_one(store, mid):
        st["undo"] = {"ids": [mid], "folders": []}
        await query.answer("🗑 Moved to Trash.")
    if st["mode"] == "browse" and st.get("ret") == "results":
        await show_results(context, query, chat_id, st)
    else:
        await show_listing(context, query, chat_id, st)
    return


@_on("cpy", "mov")
async def _cb_cpy(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    mid = int(data[4:])
    rec = await db(store.get_file, mid)
    if rec is None:
        return
    st.update(mode="copy" if data.startswith("cpy:") else "move", src_ids=[mid],
              path=normalize_path(rec["folder"]), page=0, multi=False)
    await show_listing(context, query, chat_id, st)
    return


@_on("act")
async def _cb_act(context, query, chat_id, uid, st, data) -> None:
    return await _act_here(context, query, chat_id, st)


@_on("stoh")
async def _cb_stoh(context, query, chat_id, uid, st, data) -> None:
    st["pending"] = None
    await query.answer("📨 Send files now.")
    return


@_on("newf")
async def _cb_newf(context, query, chat_id, uid, st, data) -> None:
    st.update(pending="new_folder", pending_data=None)
    await send_prompt(context, query, chat_id, st,
                 f"Send the new folder name. It will be created in {views.esc(normalize_path(st['path']))}.",
                 InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
    return


@_on("rdir")
async def _cb_rdir(context, query, chat_id, uid, st, data) -> None:
    path = normalize_path(st["path"])
    if path == "Root":
        await query.answer("⚠️ The top folder cannot be renamed.", show_alert=True)
        return
    st.update(pending="rename_folder", pending_data=path)
    await send_prompt(context, query, chat_id, st, "Send the new name for this folder.",
                 InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
    return


@_on("mvf")
async def _cb_mvf(context, query, chat_id, uid, st, data) -> None:
    st.update(mode="movefolder", src_folder=normalize_path(st["path"]), path="Root", page=0)
    await show_listing(context, query, chat_id, st)
    return


@_on("dtree", "dtreey")
async def _cb_dtree(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    path = normalize_path(st["path"])
    if path == "Root":
        await query.answer("⚠️ The top folder cannot be deleted.", show_alert=True)
        return
    if data == "dtree":
        await render(context, query, chat_id,
                     f"🗑 Delete <b>{views.esc(path)}</b> and everything in it?\n"
                     f"📄 {await db(store.tree_file_count, path)} file(s) will move to Trash.",
                     views.confirm_markup("dtreey", "sel:back"))
        return
    folders = [p for p in await db(store.all_folder_paths) if p == path or p.startswith(path + "/")]
    ids = await db(services.trash_folder, store, path)
    st["undo"] = {"ids": ids, "folders": folders}
    st["path"] = parent_path(path)
    st.update(mode="browse", page=0)
    await query.answer(f"🗑 Moved {len(ids)} file(s) to Trash.", show_alert=True)
    await show_listing(context, query, chat_id, st)
    return


@_on("share", "mk", "unshare")
async def _cb_share(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    parts = data.split(":")
    mid = int(parts[1])
    rec = await db(store.get_file, mid)
    if rec is None:
        return
    if parts[0] == "unshare":
        await db(services.revoke_file_share, store, mid)
        await query.answer("🔒 Share link revoked.")
        await show_panel(context, query, chat_id, mid)
        return
    if parts[0] == "mk":
        await db(services.share_file, store, mid, int(parts[2]), parts[3] == "1")
        rec = await db(store.get_file, mid)
    if not await db(store.find_by_share_token, rec.get("share_token")):
        await render(context, query, chat_id, "🔗 How long should the link work?",
                     views.expiry_markup(f"mk:{mid}", f"fi:{mid}"))
        return
    me = await context.bot.get_me()
    link = f"https://t.me/{me.username}?start=f_{rec['share_token']}"
    await render(context, query, chat_id,
                 views.share_text(rec["filename"], link, rec["share_expires_at"], bool(rec.get("share_once"))),
                 views.share_markup(f"unshare:{mid}", f"fi:{mid}"))
    return


@_on("fsh", "fsmk", "fsrm")
async def _cb_fsh(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    path = normalize_path(st["path"])
    if path == "Root":
        return
    if data == "fsrm":
        await db(services.revoke_folder_share, store, path)
        await query.answer("🔒 Share link revoked.")
        await show_listing(context, query, chat_id, st)
        return
    if data.startswith("fsmk:"):
        _, hours, once = data.split(":")
        await db(services.share_folder, store, path, int(hours), once == "1")
    share = await db(store.get_folder_share, path)
    if share is None:
        await render(context, query, chat_id,
                     f"🔗 Share all {await db(store.tree_file_count, path)} file(s) in {views.esc(path)}, "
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


@_on("pinf")
async def _cb_pinf(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    path = normalize_path(st["path"])
    if path != "Root":
        pinned = await db(store.toggle_pin, path)
        await query.answer("📌 Pinned to the main menu." if pinned else "📌 Unpinned.")
        await show_listing(context, query, chat_id, st)
    return


@_on("pin")
async def _cb_pin(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    pins, idx = await db(store.pins), int(data[4:])
    if idx < len(pins):
        st.update(mode="browse", path=pins[idx], page=0, cpage=0, multi=False, selected=set(), pending=None)
        await show_listing(context, query, chat_id, st)
    return


@_on("rf")
async def _cb_rf(context, query, chat_id, uid, st, data) -> None:
    idx = int(data[3:])
    if idx < len(st["recents"]):
        st.update(path=st["recents"][idx], page=0)
        await show_listing(context, query, chat_id, st)
    return


@_on("of")
async def _cb_of(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    rec = await db(store.get_file, int(data[3:]))
    if rec is None or rec.get("deleted_at"):
        return
    path = normalize_path(rec["folder"])
    files = views.favourites_first(await db(store.list_files, path, sort=st["sort"]), st["sort"])
    at = [f["message_id"] for f in files].index(rec["message_id"])
    st.update(mode="browse", path=path, page=0, cpage=at // PAGE_SIZE, multi=False,
              selected=set(), pending=None)
    await show_listing(context, query, chat_id, st)
    return


@_on("tag", "note")
async def _cb_tag(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    kind, mid = data.split(":")
    rec = await db(store.get_file, int(mid))
    if rec is None:
        return
    st.update(pending=f"set_{kind}", pending_data=int(mid))
    ask = ("🔖 Send tags separated by commas, for example college, receipts."
           if kind == "tag" else "📝 Send a note for this file.")
    await send_prompt(context, query, chat_id, st, f"{ask}\nSend - to clear.",
                 InlineKeyboardMarkup([[B("❌ Cancel", callback_data=f"fi:{mid}")]]))
    return


@_on("tg")
async def _cb_tg(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    idx = int(data[3:])
    if idx < len(st["tags"]):
        tag = st["tags"][idx]
        st.update(results=await db(store.files_with_tag, tag), rtitle=f"Tag: #{tag}",
                  rextra=[[B("◀ Back to tags", callback_data="m:tags")]], rpage=0, ret="results")
        await show_results(context, query, chat_id, st)
    return


@_on("dclean")
async def _cb_dclean(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    count = sum(len(g) - 1 for g in await db(store.duplicate_groups))
    await render(context, query, chat_id,
                 f"🧹 Move {count} extra copy(ies) to Trash? One copy of each file is kept.",
                 views.confirm_markup("dcleany", "m:dupes"))


@_on("dcleany")
async def _cb_dcleany(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    extras = [f["message_id"] for g in await db(store.duplicate_groups) for f in g[1:]]
    for mid in extras:
        await _trash_one(store, mid)
    st.update(undo={"ids": extras, "folders": []}, ret="results", results=[],
              rtitle="Duplicates cleaned", rextra=None, rpage=0)
    await query.answer(f"🧹 Moved {len(extras)} copy(ies) to Trash.")
    await show_results(context, query, chat_id, st)
    return


@_on("dup")
async def _cb_dup(context, query, chat_id, uid, st, data) -> None:
    return await _duplicate_choice(context, query, chat_id, st, data[4:])


@_on("trs")
async def _cb_trs(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    await db(services.restore_one, store, int(data[4:]))
    await query.answer("♻️ Restored.")
    await show_trash(context, query, chat_id, st)
    return


@_on("trd")
async def _cb_trd(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    mid = int(data[4:])
    rec = await db(store.get_file, mid)
    if rec and rec.get("deleted_at"):
        await render(context, query, chat_id,
                     f"🗑 Delete <b>{views.esc(rec['filename'])}</b> for good? This cannot be undone.",
                     views.confirm_markup(f"trdy:{mid}", "tp:0"))
    return


@_on("trdy")
async def _cb_trdy(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    mid = int(data[5:])
    rec = await db(store.get_file, mid)
    if not rec or not rec.get("deleted_at"):
        return
    _, kept = await services.delete_forever(context.bot, ARCHIVE_CHAT_ID, store, [mid])
    await query.answer(services.delete_report(1 - len(kept), len(kept)), show_alert=bool(kept))
    await show_trash(context, query, chat_id, st)
    return


@_on("trempty")
async def _cb_trempty(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    await render(context, query, chat_id,
                 f"🗑 Delete all {len(await db(store.list_trash))} file(s) in Trash for good? This cannot be undone.",
                 views.confirm_markup("trempty_yes", "tp:0"))
    return


@_on("trempty_yes")
async def _cb_trempty_yes(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    ids = [r["message_id"] for r in await db(store.list_trash)]
    deleted, kept = await services.delete_forever(context.bot, ARCHIVE_CHAT_ID, store, ids)
    await query.answer(services.delete_report(len(deleted), len(kept)), show_alert=bool(kept))
    await show_trash(context, query, chat_id, st)
    return


@_on("tp")
async def _cb_tp(context, query, chat_id, uid, st, data) -> None:
    st["tpage"] = int(data[3:])
    await show_trash(context, query, chat_id, st)
    return


@_on("rp")
async def _cb_rp(context, query, chat_id, uid, st, data) -> None:
    st["rpage"] = int(data[3:])
    await show_results(context, query, chat_id, st)
    return


@_on("sn")
async def _cb_sn(context, query, chat_id, uid, st, data) -> None:
    st["rdays"] = int(data[3:])
    await _rerun_search(context, query, chat_id, st)
    return


@_on("sa")
async def _cb_sa(context, query, chat_id, uid, st, data) -> None:
    st["rhere"] = st.get("search_from") if data == "sa:here" else None
    await _rerun_search(context, query, chat_id, st)
    return


@_on("sh")
async def _cb_sh(context, query, chat_id, uid, st, data) -> None:
    st.update(pending="search", pending_data=normalize_path(st["path"]))
    await send_prompt(context, query, chat_id, st,
                 f"Type part of a file name to search in {views.esc(normalize_path(st['path']))}.",
                 InlineKeyboardMarkup([[B("❌ Cancel", callback_data="back")]]))
    return


@_on("bt")
async def _cb_bt(context, query, chat_id, uid, st, data) -> None:
    store: Store = context.bot_data["store"]
    t = data[3:]
    recs = [r for r in await db(store.all_files) if effective_type(r) == t]
    recs.sort(key=lambda r: r.get("stored_at") or "", reverse=True)
    st.update(results=recs, rtitle=f"Files of type {t}",
              rextra=[[B("◀ Back to types", callback_data="m:bytype")]], rpage=0, ret="results")
    await show_results(context, query, chat_id, st)
    return


@_on("sc")
async def _cb_sc(context, query, chat_id, uid, st, data) -> None:
    idx = int(data[3:])
    if idx < len(st["schildren"]):
        st["storage"] = child_path(st["storage"], st["schildren"][idx])
    await show_storage(context, query, chat_id, st)
    return


@_on("scup")
async def _cb_scup(context, query, chat_id, uid, st, data) -> None:
    st["storage"] = parent_path(st["storage"])
    await show_storage(context, query, chat_id, st)
    return


@_on("pp")
async def _cb_pp(context, query, chat_id, uid, st, data) -> None:
    await home(context, query, chat_id, int(data[3:]))


@_on("tgp")
async def _cb_tgp(context, query, chat_id, uid, st, data) -> None:
    await _show_tags(context, query, chat_id, st, int(data[4:]))


@_on("tlm")
async def _cb_tlm(context, query, chat_id, uid, st, data) -> None:
    await show_timeline_menu(context, query, chat_id, int(data[4:]))


@_on("tl")
async def _cb_tl(context, query, chat_id, uid, st, data) -> None:
    await show_timeline(context, query, chat_id, st, data[3:])
    return


@_on("bd")
async def _cb_bd(context, query, chat_id, uid, st, data) -> None:
    return


async def _show_tags(ctx, query, chat_id, st, page: int) -> None:
    store: Store = ctx.bot_data["store"]
    counts = await db(store.tag_counts)
    st["tags"] = [t for t, _ in counts]
    chunk, page, total = views.paginate(counts, page, 40)
    rows = [[B(f"🔖 {t} ({n})"[:60], callback_data=f"tg:{page * 40 + i}")] for i, (t, n) in enumerate(chunk)]
    nav = views.nav_row(page, total, prefix="tgp")
    if nav:
        rows.append(nav)
    text = "🔖 <b>Tags</b>\n" + ("Choose a tag." if counts else "No tags yet. Open a file and tap Tags.")
    await render(ctx, query, chat_id, text, InlineKeyboardMarkup(rows + views.back_menu_rows()))


async def _main_entry(ctx, query, chat_id, uid, st, key) -> None:
    store: Store = ctx.bot_data["store"]
    if key in ("browse", "store", "rename", "delete"):
        st.update(mode=key, path="Root", page=0, cpage=0, multi=False, selected=set(),
                  src_ids=[], pending=None, ret="list")
        await show_listing(ctx, query, chat_id, st)
    elif key == "inbox":
        await db(store.create_folder, INBOX)
        st.update(mode="browse", path=INBOX, page=0, cpage=0, multi=False, selected=set(), pending=None)
        await show_listing(ctx, query, chat_id, st)
    elif key == "recent":
        st.update(results=await db(store.recent, RECENT_N), rtitle="Recent files", rextra=None, rpage=0, ret="results")
        await show_results(ctx, query, chat_id, st)
    elif key == "favs":
        st.update(results=await db(store.favourites), rtitle="Favourites", rextra=None, rpage=0, ret="results")
        await show_results(ctx, query, chat_id, st)
    elif key == "search":
        st.update(pending="search", pending_data=None, rhere=None)
        await send_prompt(ctx, query, chat_id, st, "🔍 Type part of a file name to search.",
                     InlineKeyboardMarkup(views.back_menu_rows()))
    elif key == "timeline":
        await show_timeline_menu(ctx, query, chat_id)
    elif key == "bytype":
        text, kb = views.bytype_menu()
        await render(ctx, query, chat_id, text, kb)
    elif key == "trash":
        st.update(ret="trash", tpage=0)
        await show_trash(ctx, query, chat_id, st)
    elif key == "stats":
        await render(ctx, query, chat_id, await db(views.stats_text, store),
                     InlineKeyboardMarkup(views.back_menu_rows()))
    elif key == "storage":
        st.update(storage="Root")
        await show_storage(ctx, query, chat_id, st)
    elif key == "tags":
        await _show_tags(ctx, query, chat_id, st, 0)
    elif key == "dupes":
        groups = await db(store.duplicate_groups)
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
