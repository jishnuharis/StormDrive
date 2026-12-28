"""The screens: listing, search results, file panel, Trash and storage."""

from __future__ import annotations

from dbthread import db


from datetime import datetime

import views
from cards import clear_cards, show_browse
from config import IST, OWNER_ID
from paths import normalize_path
from session import render, st_for
from store import Store
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup
from timeline import bounds_for


async def show_listing(ctx, query, chat_id: int, st: dict) -> None:
    store: Store = ctx.bot_data["store"]
    st["ret"] = "list"
    if st["mode"] == "browse":
        await show_browse(ctx.bot, chat_id, store, st, query)
        return
    await clear_cards(ctx.bot, chat_id, st)
    text, kb = await db(views.listing, store, st)
    await render(ctx, query, chat_id, text, kb)


async def show_results(ctx, query, chat_id: int, st: dict) -> None:
    store: Store = ctx.bot_data["store"]
    st["ret"] = "results"
    fresh = [await db(store.get_file, r["message_id"]) for r in st["results"]]
    st["results"] = [r for r in fresh if r and not r.get("deleted_at")]
    text, kb = views.results_view(st["rtitle"], st["results"], st, "rp", extra_top=st.get("rextra"))
    await render(ctx, query, chat_id, text, kb)


async def show_panel(ctx, query, chat_id: int, mid: int) -> None:
    store: Store = ctx.bot_data["store"]
    rec = await db(store.get_file, mid)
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
    items = await db(store.list_trash)
    await render(ctx, query, chat_id, views.trash_text(items), views.trash_markup(items, st))


async def show_storage(ctx, query, chat_id: int, st: dict) -> None:
    store: Store = ctx.bot_data["store"]
    text, kb = await db(views.storage_text, store, st["storage"])
    st["schildren"] = await db(store.list_subfolders, normalize_path(st["storage"]))
    await render(ctx, query, chat_id, text, kb)


async def home(ctx, query, chat_id: int, pin_page: int = 0) -> None:
    store: Store = ctx.bot_data["store"]
    await render(ctx, query, chat_id, await db(views.home_text, store), views.main_menu(await db(store.pins), pin_page))


async def show_timeline_menu(ctx, query, chat_id: int, page: int = 0) -> None:
    store: Store = ctx.bot_data["store"]
    text, kb = await db(views.timeline_menu, store, datetime.now(IST), page)
    await render(ctx, query, chat_id, text, kb)


async def show_timeline(ctx, query, chat_id: int, st: dict, key: str) -> None:
    store: Store = ctx.bot_data["store"]
    bounds = bounds_for(key, datetime.now(IST))
    if bounds is None:
        return
    title, start, end = bounds
    st.update(results=await db(store.stored_between, start, end), rtitle=title, rpage=0, ret="results",
              rextra=[[B("◀ Timeline", callback_data="m:timeline")]])
    await show_results(ctx, query, chat_id, st)
