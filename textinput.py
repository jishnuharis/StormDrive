"""Typed answers to the bot's prompts."""

from __future__ import annotations


from actions import _search_extra
from cards import clear_cards
from media import classify_by_extension
from pathlib import Path
from paths import child_path, parent_path
from screens import show_listing, show_panel, show_results
from session import _remember, clear_prompt, owner_only, st_for
from sharing import try_password
from store import Store
from telegram import Update
from telegram.ext import ContextTypes


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await try_password(update, context) or not owner_only(update):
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
        problem = None
        if "/" in text:
            problem = "⚠️ File names cannot contain '/'."
        elif old and store.name_taken(old["folder"], text, mid):
            problem = "⚠️ A file with that name is already in this folder."
        if problem:
            _remember(st, update.message, await update.message.reply_text(problem))
            return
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
        if "/" in text:
            await update.message.reply_text("⚠️ File names cannot contain '/'. Nothing was renamed.")
            st.update(pending=None, pending_data=None)
            await show_listing(context, None, chat_id, st)
            return
        if "{n}" not in text:
            text = text + " {n}"
        for i, rec in enumerate(recs, start=1):
            new_name = text.replace("{n}", str(i))
            suffix = Path(rec["filename"]).suffix
            if suffix and not new_name.lower().endswith(suffix.lower()):
                new_name += suffix
            if new_name != rec["filename"]:
                store.update_file(rec["message_id"],
                                  filename=store.unique_name(rec["folder"], rec["type"], new_name))
        st.update(pending=None, pending_data=None, multi=False, selected=set())
        await update.message.reply_text(f"✅ Renamed {len(recs)} file(s).")
        await show_listing(context, None, chat_id, st)
        return

    st["pending"] = None
