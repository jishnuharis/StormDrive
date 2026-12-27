"""Sending archive files out, including share links."""

from __future__ import annotations

import asyncio
import logging

from config import ARCHIVE_CHAT_ID
from store import Store
from telegram import Update
from telegram.error import RetryAfter

log = logging.getLogger(__name__)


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
        if rec.get("share_once"):
            store.revoke_share_token(rec["message_id"])
    except Exception:
        await update.message.reply_text("⚠️ This file is no longer available.")


async def _send_files(bot, chat_id: int, ids: list[int]) -> int:
    """Copy archive messages to a chat, waiting out Telegram's flood limit."""
    sent = 0
    for mid in ids:
        for _ in range(2):
            try:
                await bot.copy_message(chat_id=chat_id, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
                sent += 1
                break
            except RetryAfter as exc:
                wait = exc.retry_after
                await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 1)
            except Exception:
                log.warning("could not send %s", mid)
                break
    return sent


async def _open_folder_share(update: Update, context, token: str) -> None:
    store: Store = context.bot_data["store"]
    share = store.find_folder_share(token)
    if share is None:
        await update.message.reply_text("⚠️ This share link is invalid, expired, or has been revoked.")
        return
    if share["once"]:
        store.revoke_folder_share(share["path"])
    ids = [f["message_id"] for f in store.tree_files(share["path"])]
    sent = await _send_files(context.bot, update.effective_chat.id, ids)
    await update.message.reply_text(f"📤 Sent {sent} file(s)." if sent else "📭 No files to send.")
