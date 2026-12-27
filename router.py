"""Inline button presses."""

from __future__ import annotations

from dbthread import db

import logging

import views
import services
from actions import _act_here, _bulk, _rerun_search, _selection, _trash_one
from archive import send_backup, send_disk_report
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
        count, _ = await db(store.totals)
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
    if data.startswith("sel:"):
        return await _selection(context, query, chat_id, st, data[4:])
    if data.startswith("mb:"):
        return await _bulk(context, query, chat_id, st, data[3:])
    if data.startswith("mbt:"):
        t = data[4:]
        n = 0
        for mid in list(st["selected"]):
            if await db(store.update_file, mid, type=t):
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
        await db(store.update_file, int(mid), favourite=val == "1")
        await show_panel(context, query, chat_id, int(mid))
        return
    if data.startswith("typ:"):
        mid = int(data[4:])
        await render(context, query, chat_id, "🏷 Choose a type for this file.",
                     views.type_menu(f"st:{mid}", extra_cb=f"fi:{mid}"))
        return
    if data.startswith("st:"):
        _, mid, t = data.split(":")
        await db(store.update_file, int(mid), type=t)
        await show_panel(context, query, chat_id, int(mid))
        return
    if data.startswith("ren:"):
        mid = int(data[4:])
        rec = await db(store.get_file, mid)
        if rec is None:
            return
        st.update(pending="rename_file", pending_data=mid)
        await send_prompt(context, query, chat_id, st,
                     f"Send the new name for <b>{views.esc(rec['filename'])}</b>.",
                     InlineKeyboardMarkup([[B("❌ Cancel", callback_data=f"fi:{mid}")]]))
        return
    if data.startswith("del:"):
        mid = int(data[4:])
        if await _trash_one(store, mid):
            st["undo"] = {"ids": [mid], "folders": []}
            await query.answer("🗑 Moved to Trash.")
        if st["mode"] == "browse" and st.get("ret") == "results":
            await show_results(context, query, chat_id, st)
        else:
            await show_listing(context, query, chat_id, st)
        return
    if data.startswith("cpy:") or data.startswith("mov:"):
        mid = int(data[4:])
        rec = await db(store.get_file, mid)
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

    if data.startswith(("share:", "mk:", "unshare:")):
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

    if data == "fsh" or data.startswith(("fsmk:", "fsrm")):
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

    if data == "pinf":
        path = normalize_path(st["path"])
        if path != "Root":
            pinned = await db(store.toggle_pin, path)
            await query.answer("📌 Pinned to the main menu." if pinned else "📌 Unpinned.")
            await show_listing(context, query, chat_id, st)
        return
    if data.startswith("pin:"):
        pins, idx = await db(store.pins), int(data[4:])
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
    if data.startswith(("tag:", "note:")):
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
    if data.startswith("tg:"):
        idx = int(data[3:])
        if idx < len(st["tags"]):
            tag = st["tags"][idx]
            st.update(results=await db(store.files_with_tag, tag), rtitle=f"Tag: #{tag}",
                      rextra=[[B("◀ Back to tags", callback_data="m:tags")]], rpage=0, ret="results")
            await show_results(context, query, chat_id, st)
        return
    if data == "dclean":
        extras = [f["message_id"] for g in await db(store.duplicate_groups) for f in g[1:]]
        for mid in extras:
            await _trash_one(store, mid)
        st.update(undo={"ids": extras, "folders": []}, ret="results", results=[],
                  rtitle="Duplicates cleaned", rextra=None, rpage=0)
        await query.answer(f"🧹 Moved {len(extras)} copy(ies) to Trash.")
        await show_results(context, query, chat_id, st)
        return

    if data.startswith("dup:"):
        return await _duplicate_choice(context, query, chat_id, st, data[4:])

    if data.startswith("trs:"):
        await db(services.restore_one, store, int(data[4:]))
        await query.answer("♻️ Restored.")
        await show_trash(context, query, chat_id, st)
        return
    if data.startswith("trd:"):
        mid = int(data[4:])
        rec = await db(store.get_file, mid)
        if rec and rec.get("deleted_at"):
            await render(context, query, chat_id,
                         f"🗑 Delete <b>{views.esc(rec['filename'])}</b> for good? This cannot be undone.",
                         views.confirm_markup(f"trdy:{mid}", "tp:0"))
        return
    if data.startswith("trdy:"):
        mid = int(data[5:])
        rec = await db(store.get_file, mid)
        if not rec or not rec.get("deleted_at"):
            return
        await db(store.hard_delete_file, mid)
        try:
            await context.bot.delete_message(ARCHIVE_CHAT_ID, mid)
        except Exception:
            pass
        await query.answer("🗑 Deleted for good.")
        await show_trash(context, query, chat_id, st)
        return
    if data == "trempty":
        await render(context, query, chat_id,
                     f"🗑 Delete all {len(await db(store.list_trash))} file(s) in Trash for good? This cannot be undone.",
                     views.confirm_markup("trempty_yes", "tp:0"))
        return
    if data == "trempty_yes":
        ids = await db(store.purge_trash, -1)  # everything, including this very second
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
        recs = [r for r in await db(store.all_files) if effective_type(r) == t]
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

    if data.startswith("tl:"):
        await show_timeline(context, query, chat_id, st, data[3:])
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
        counts = await db(store.tag_counts)
        st["tags"] = [t for t, _ in counts][:40]
        rows = [[B(f"🔖 {t} ({n})"[:60], callback_data=f"tg:{i}")] for i, (t, n) in enumerate(counts[:40])]
        text = "🔖 <b>Tags</b>\n" + ("Choose a tag." if counts else "No tags yet. Open a file and tap Tags.")
        await render(ctx, query, chat_id, text, InlineKeyboardMarkup(rows + views.back_menu_rows()))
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
