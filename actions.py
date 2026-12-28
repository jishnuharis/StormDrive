"""Actions on files and folders: trash, search, multi-select and move or copy."""

from __future__ import annotations

from dbthread import db


import services
import views
from config import ARCHIVE_CHAT_ID, IST, PAGE_SIZE
from datetime import datetime, timedelta
from paths import normalize_path, now_ist_iso
from screens import show_listing, show_results
from session import render, send_prompt
from sharing import _send_files
from store import Store
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup


async def _trash_one(store: Store, mid: int) -> bool:
    return bool(await db(services.trash_files, store, [mid]))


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
    recs = await db(store.search, st["rq"], folder=st.get("rhere"), since=since)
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
        recs = [await db(store.get_file, m) for m in st["selected"]]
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
            await db(store.update_file, mid, favourite=True)
        await query.answer("⭐ Marked as favourites.")
    elif key in ("copy", "move"):
        st.update(mode=key, src_ids=ids, path="Root", page=0, multi=False)
        st["selected"] = set()
        await show_listing(ctx, query, chat_id, st)
        return
    elif key == "del":
        trashed = []
        for mid in ids:
            if await _trash_one(store, mid):
                trashed.append(mid)
        st["undo"] = {"ids": trashed, "folders": []}
        await query.answer(f"🗑 Moved {len(trashed)} file(s) to Trash.")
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
        await db(store.touch_folder, dest)
    if mode == "move":
        moved = await db(store.move_files, st["src_ids"], dest)
        await query.answer(f"🔀 Moved {moved} file(s).")
    elif mode == "copy":
        copied = failed = 0
        for mid in st["src_ids"]:
            rec = await db(store.get_file, mid)
            if rec is None or rec.get("deleted_at"):
                continue
            try:
                new = await ctx.bot.copy_message(chat_id=ARCHIVE_CHAT_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except Exception:
                failed += 1
                continue
            clone = dict(rec)
            clone.update(
                message_id=new.message_id, folder=dest, favourite=False, share_token=None,
                share_expires_at=None, deleted_at=None, trash_origin=None, stored_at=now_ist_iso(),
                filename=await db(store.unique_name, dest, rec["type"], rec["filename"]),
            )
            await db(store.add_file, clone)
            copied += 1
        note = f" {failed} could not be copied." if failed else ""
        await query.answer(f"📋 Copied {copied} file(s).{note}", show_alert=bool(failed))
    elif mode == "movefolder":
        try:
            _, new_full = await db(store.move_folder, st.get("src_folder"), dest)
        except ValueError as exc:
            await query.answer(str(exc)[:190], show_alert=True)
            return
        st.update(path=new_full)
        await query.answer("📁 Folder moved.")
    st.update(mode="browse", path=st["path"] if mode == "movefolder" else dest,
              src_ids=[], src_folder=None, page=0, cpage=0)
    await show_listing(ctx, query, chat_id, st)
