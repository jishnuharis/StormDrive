"""Cards view: one contact-sheet photo per page, edited in place when paging.

A page shows up to SHEET_PER_PAGE files as a grid of thumbnails, numbered in
reading order. The numbered buttons below the image open that file's panel.
Paging edits the same message, so the chat never fills up with cards.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup, InputMediaPhoto
from telegram.error import BadRequest

from config import THUMB_DIR
from media import (
    SHEET_CELL,
    effective_type,
    fetch_thumbnail_bytes,
    file_type_emoji,
    format_bytes,
    format_duration,
    render_contact_sheet,
    render_thumbnail,
    thumb_cache_path,
)
from views import esc

log = logging.getLogger(__name__)

SHEET_COLS = 4
SHEET_ROWS = 3
SHEET_PER_PAGE = SHEET_COLS * SHEET_ROWS
BUTTONS_PER_ROW = 6
NAME_LIMIT = 32


async def _cell_bytes(bot, rec: dict) -> bytes:
    """Return a cell-sized JPEG thumbnail for ``rec``, using the disk cache when possible."""
    cache_key = f"{rec.get('file_unique_id') or rec['message_id']}-cell"
    path = thumb_cache_path(THUMB_DIR, cache_key)
    try:
        if path.exists():
            return path.read_bytes()
    except OSError:
        pass
    source = None
    if rec.get("thumb_file_id"):
        source = await fetch_thumbnail_bytes(bot, rec["thumb_file_id"])
    jpeg = render_thumbnail(source, effective_type(rec), rec.get("duration"), size=SHEET_CELL)
    try:
        path.write_bytes(jpeg)
    except OSError:
        log.warning("could not write thumbnail cache for %s", cache_key)
    return jpeg


def _short(name: str) -> str:
    return name if len(name) <= NAME_LIMIT else name[: NAME_LIMIT - 1] + "…"


def sheet_page(recs: list[dict], page: int) -> tuple[list[dict], int, int]:
    total_pages = max(1, math.ceil(len(recs) / SHEET_PER_PAGE))
    page = max(0, min(page, total_pages - 1))
    return recs[page * SHEET_PER_PAGE:(page + 1) * SHEET_PER_PAGE], page, total_pages


def sheet_caption(chunk: list[dict], page: int, total_pages: int, total_files: int) -> str:
    lines = [f"🖼 <b>Cards, page {page + 1} of {total_pages}</b> ({total_files} file(s) in this view)"]
    for i, rec in enumerate(chunk, start=1):
        parts = [effective_type(rec), format_bytes(rec.get("file_size"))]
        if rec.get("duration"):
            parts.append(format_duration(rec["duration"]))
        lines.append(f"{i}. {file_type_emoji(effective_type(rec))} {esc(_short(rec['filename']))} "
                     f"<i>({esc(' · '.join(p for p in parts if p))})</i>")
    lines.append("Tap a number to open that file.")
    return "\n".join(lines)


def sheet_keyboard(chunk: list[dict], page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows: list[list[B]] = []
    number_row: list[B] = []
    for i, rec in enumerate(chunk, start=1):
        number_row.append(B(str(i), callback_data=f"fi:{rec['message_id']}"))
        if len(number_row) == BUTTONS_PER_ROW:
            rows.append(number_row)
            number_row = []
    if number_row:
        rows.append(number_row)
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(B("◀", callback_data=f"cp:{page - 1}"))
        nav.append(B(f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(B("▶", callback_data=f"cp:{page + 1}"))
        rows.append(nav)
    rows.append([B("📋 List view", callback_data="cards:off"), B("🏠 Main menu", callback_data="menu")])
    return InlineKeyboardMarkup(rows)


async def clear_cards(bot, chat_id: int, st: dict) -> None:
    for mid in st.get("card_msgs", []):
        try:
            await bot.delete_message(chat_id=chat_id, message_id=mid)
        except Exception:
            pass
    st["card_msgs"] = []


async def send_cards_page(bot, chat_id: int, store, st: dict, recs: list[dict]) -> None:
    """Show the current page as one contact-sheet photo.

    The first call sends the photo. Later calls (paging, or a refresh) edit that
    same message. If the message was removed or turned into text, it is sent again.
    """
    if not recs:
        await clear_cards(bot, chat_id, st)
        msg = await bot.send_message(
            chat_id=chat_id, text="🖼 No files to show in cards view here.",
            reply_markup=InlineKeyboardMarkup([[B("📋 List view", callback_data="cards:off"),
                                                B("🏠 Main menu", callback_data="menu")]]),
        )
        st["card_msgs"] = [msg.message_id]
        return

    chunk, page, total_pages = sheet_page(recs, st.get("cpage", 0))
    st["cpage"] = page
    thumbs = await asyncio.gather(*(_cell_bytes(bot, rec) for rec in chunk))
    photo = render_contact_sheet(list(thumbs), SHEET_COLS)
    caption = sheet_caption(chunk, page, total_pages, len(recs))
    keyboard = sheet_keyboard(chunk, page, total_pages)

    existing = st.get("card_msgs") or []
    if existing:
        try:
            await bot.edit_message_media(
                chat_id=chat_id, message_id=existing[0],
                media=InputMediaPhoto(media=io.BytesIO(photo), caption=caption, parse_mode="HTML"),
                reply_markup=keyboard,
            )
            return
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            log.info("sheet could not be edited, sending a new one: %s", exc)
        except Exception:
            log.exception("sheet edit failed, sending a new one")
        await clear_cards(bot, chat_id, st)

    msg = await bot.send_photo(
        chat_id=chat_id, photo=io.BytesIO(photo), caption=caption,
        parse_mode="HTML", reply_markup=keyboard,
    )
    st["card_msgs"] = [msg.message_id]
