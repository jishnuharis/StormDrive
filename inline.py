"""Inline mode: type @yourbot and some words in any chat to send a stored file.

Only the owner gets results. Each result reuses the Telegram file ID recorded
when the file was stored, so nothing is downloaded or copied again. Files
stored before this existed get an ID on the next /backfill.
"""

from __future__ import annotations

from telegram import (
    InlineQueryResultCachedAudio,
    InlineQueryResultCachedDocument,
    InlineQueryResultCachedPhoto,
    InlineQueryResultCachedSticker,
    InlineQueryResultCachedVideo,
    InlineQueryResultCachedVoice,
    Update,
)
from telegram.ext import ContextTypes

from config import OWNER_ID
from store import Store

MAX_RESULTS = 25
TITLE_LIMIT = 64


def _result(rec: dict):
    """Build the inline result for one stored file, or None if it cannot be sent inline."""
    rid = str(rec["message_id"])
    fid = rec["send_file_id"]
    title = (rec.get("filename") or "file")[:TITLE_LIMIT]
    kind = rec.get("send_kind")
    if kind == "document":
        return InlineQueryResultCachedDocument(rid, title, fid)
    if kind == "video":
        return InlineQueryResultCachedVideo(rid, fid, title)
    if kind == "photo":
        return InlineQueryResultCachedPhoto(rid, fid, title=title)
    if kind == "audio":
        return InlineQueryResultCachedAudio(rid, fid)
    if kind == "voice":
        return InlineQueryResultCachedVoice(rid, fid, title)
    if kind == "sticker":
        return InlineQueryResultCachedSticker(rid, fid)
    return None


def results_for(store: Store, text: str) -> list:
    """Newest matching files that can be sent inline, up to MAX_RESULTS."""
    results = []
    for rec in store.search(text):
        if not rec.get("send_file_id"):
            continue
        built = _result(rec)
        if built is not None:
            results.append(built)
        if len(results) == MAX_RESULTS:
            break
    return results


async def on_inline(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.inline_query
    if query is None:
        return
    if query.from_user.id != OWNER_ID:
        await query.answer([], cache_time=0, is_personal=True)
        return
    store: Store = context.bot_data["store"]
    await query.answer(results_for(store, (query.query or "").strip()),
                       cache_time=5, is_personal=True)
