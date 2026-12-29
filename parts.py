"""Files over one Telegram message: stored as several messages, shown as one file."""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import RetryAfter

import mtproto
from config import ARCHIVE_CHAT_ID, DATA_DIR

EDGE = 8 * 1024 * 1024
NOTICE = "\U0001F4E6 {name} is too large for Telegram to send as one file. Download it from the Mini App."


async def iter_file(store, mid: int, start: int, end: int):
    """Yield bytes ``start`` to ``end`` (inclusive) of a split file, across its parts."""
    base = 0
    for part_id, size in store.get_parts(mid):
        low, high = max(start, base), min(end, base + size - 1)
        if low <= high:
            sent = 0
            async for chunk in mtproto.iter_bytes(part_id, low - base, high - base):
                sent += len(chunk)
                yield chunk
            if sent != high - low + 1:
                raise OSError(f"part {part_id} is incomplete or missing")
        base += size


async def download_edges(store, mid: int, target, size: int) -> bool:
    """The start and end of a split file, enough to draw a video frame or cover art."""
    with open(target, "wb") as out:
        for start, end in ((0, min(EDGE, size) - 1), (max(0, size - EDGE), size - 1)):
            out.seek(start)
            async for chunk in iter_file(store, mid, start, end):
                out.write(chunk)
    return True


async def _copy(bot, chat_id: int, mid: int):
    for attempt in range(5):
        try:
            return await bot.copy_message(chat_id=chat_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
        except RetryAfter as exc:
            wait = exc.retry_after
            wait = wait.total_seconds() if hasattr(wait, "total_seconds") else wait
            if attempt == 4 or wait > 60:
                raise
            await asyncio.sleep(wait + 1)


async def copy_file(bot, store, chat_id: int, mid: int):
    """copy_message that knows about split files.

    Into the archive group every part is copied. Anywhere else a note is sent instead.
    """
    found = store.get_parts(mid)
    if not found:
        return await bot.copy_message(chat_id=chat_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
    if chat_id != ARCHIVE_CHAT_ID:
        rec = store.get_file(mid)
        public = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
        if not public:
            return await bot.send_message(chat_id=chat_id, text=NOTICE.format(name=rec["filename"]))
        from web.grants import SHARE_CODE_TTL, Grants  # imported here: web imports this module

        code = Grants(DATA_DIR / "grants.db").new_code(mid, SHARE_CODE_TTL)
        return await bot.send_message(
            chat_id=chat_id,
            text=f"\U0001F4E6 {rec['filename']}\nThe button works once, within an hour.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
                "\u2B07\uFE0F Download", url=f"{public}/download/{mid}?code={code}")]]))
    copies = []
    try:
        for part_id, size in found:
            copies.append(((await _copy(bot, chat_id, part_id)).message_id, size))
    except Exception:
        for new_id, _size in copies:
            await bot.delete_message(chat_id=chat_id, message_id=new_id)
        raise
    store.set_parts(copies[0][0], copies)
    return SimpleNamespace(message_id=copies[0][0])
