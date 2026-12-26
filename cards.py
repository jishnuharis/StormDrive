"""Card view: one photo per file with a rendered thumbnail and a duration badge."""

from __future__ import annotations

import io
import logging

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup

from config import OWNER_ID, THUMB_DIR
from media import (
    effective_type,
    fetch_thumbnail_bytes,
    file_type_emoji,
    format_bytes,
    format_duration,
    render_thumbnail,
    thumb_cache_path,
)
from views import esc, nav_row, paginate

log = logging.getLogger(__name__)


async def ensure_card_file_id(bot, store, rec: dict) -> str | None:
    """Return a Telegram photo file_id for the card of ``rec``, rendering it once.

    The rendered JPEG is uploaded to the owner's private chat, its file_id is
    stored, and the upload message is deleted. The file_id stays valid.
    """
    if rec.get("card_file_id"):
        return rec["card_file_id"]
    source = None
    if rec.get("thumb_file_id"):
        source = await fetch_thumbnail_bytes(bot, rec["thumb_file_id"])
    jpeg = render_thumbnail(source, effective_type(rec), rec.get("duration"))
    cache_key = rec.get("file_unique_id") or str(rec["message_id"])
    try:
        thumb_cache_path(THUMB_DIR, cache_key).write_bytes(jpeg)
    except OSError:
        log.warning("could not write thumbnail cache for %s", cache_key)
    try:
        msg = await bot.send_photo(
            chat_id=OWNER_ID, photo=io.BytesIO(jpeg), disable_notification=True
        )
    except Exception:
        log.exception("could not upload card for message %s", rec["message_id"])
        return None
    file_id = msg.photo[-1].file_id
    try:
        await bot.delete_message(chat_id=OWNER_ID, message_id=msg.message_id)
    except Exception:
        pass
    store.update_file(rec["message_id"], card_file_id=file_id)
    rec["card_file_id"] = file_id
    return file_id


def card_caption(rec: dict) -> str:
    parts = [effective_type(rec), format_bytes(rec.get("file_size"))]
    if rec.get("duration"):
        parts.append(format_duration(rec["duration"]))
    stored = (rec.get("stored_at") or "")[:10]
    if stored:
        parts.append(stored)
    return f"{file_type_emoji(effective_type(rec))} <b>{esc(rec['filename'])}</b>\n{esc(' | '.join(parts))}"


def card_keyboard(mid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        B("📂 Open", callback_data=f"fi:{mid}"),
        B("📤 Retrieve", callback_data=f"get:{mid}"),
    ]])


async def clear_cards(bot, chat_id: int, st: dict) -> None:
    for mid in st.get("card_msgs", []):
        try:
            await bot.delete_message(chat_id=chat_id, message_id=mid)
        except Exception:
            pass
    st["card_msgs"] = []


async def send_cards_page(bot, chat_id: int, store, st: dict, recs: list[dict]) -> None:
    """Send one page of cards plus a navigation message."""
    await clear_cards(bot, chat_id, st)
    chunk, page, total_pages = paginate(recs, st.get("cpage", 0))
    st["cpage"] = page
    sent: list[int] = []
    for rec in chunk:
        fid = await ensure_card_file_id(bot, store, rec)
        try:
            if fid:
                msg = await bot.send_photo(
                    chat_id=chat_id, photo=fid, caption=card_caption(rec),
                    parse_mode="HTML", reply_markup=card_keyboard(rec["message_id"]),
                )
            else:
                msg = await bot.send_message(
                    chat_id=chat_id, text=card_caption(rec), parse_mode="HTML",
                    reply_markup=card_keyboard(rec["message_id"]),
                )
            sent.append(msg.message_id)
        except Exception:
            log.exception("could not send card for message %s", rec["message_id"])
    rows = []
    nav = nav_row(page, total_pages, prefix="cp")
    if nav:
        rows.append(nav)
    rows.append([B("📋 List view", callback_data="cards:off"), B("🏠 Main menu", callback_data="menu")])
    footer = await bot.send_message(
        chat_id=chat_id,
        text=f"🖼 Cards, page {page + 1} of {total_pages}. {len(recs)} file(s) in this view.",
        reply_markup=InlineKeyboardMarkup(rows),
    )
    sent.append(footer.message_id)
    st["card_msgs"] = sent
