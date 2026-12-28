"""Sending archive files out, including share links."""

from __future__ import annotations

import asyncio
import logging
import time

from config import ARCHIVE_CHAT_ID
from sharepass import check_password
from store import Store
from telegram import Update
from telegram.error import RetryAfter

log = logging.getLogger(__name__)

_prompts: dict[int, tuple[str, str, float]] = {}  # user -> (kind, token, asked at)
_wrong: dict[tuple[int, str], list] = {}  # (user, token) -> [tries, last try]
MAX_WRONG, LOCK_SECONDS = 5, 30 * 60


def forget_prompt(uid: int) -> None:
    _prompts.pop(uid, None)


def _locked(uid: int, token: str) -> bool:
    tries, last = _wrong.get((uid, token), [0, 0])
    if tries and time.monotonic() - last > LOCK_SECONDS:
        _wrong.pop((uid, token))
        return False
    return tries >= MAX_WRONG


async def _ask(update: Update, kind: str, token: str) -> None:
    uid = update.effective_user.id
    if _locked(uid, token):
        await update.message.reply_text("⛔ Too many wrong passwords. Try again in 30 minutes.")
        return
    _prompts[uid] = (kind, token, time.monotonic())
    await update.message.reply_text("🔒 This link has a password. Send it now.")


async def try_password(update: Update, context) -> bool:
    """Treat a text message as a link password if one was asked for. True if it was."""
    uid = update.effective_user.id
    asked = _prompts.get(uid)
    if asked is None or time.monotonic() - asked[2] > 600:
        forget_prompt(uid)
        return False
    kind, token, _ = asked
    store: Store = context.bot_data["store"]
    text = (update.message.text or "").strip()
    try:
        await update.message.delete()
    except Exception:
        log.debug("could not delete a password message", exc_info=True)
    say = update.effective_chat.send_message
    if _locked(uid, token) or not await asyncio.to_thread(check_password, text, store.link_info(token)[0]):
        entry = _wrong.setdefault((uid, token), [0, 0])
        entry[0] += 1
        entry[1] = time.monotonic()
        if entry[0] >= MAX_WRONG:
            forget_prompt(uid)
        await say("⛔ Too many wrong passwords." if entry[0] >= MAX_WRONG else "⚠ Wrong password. Try again.")
        return True
    forget_prompt(uid)
    _wrong.pop((uid, token), None)
    if kind == "file":
        await _open_share(update, context, token, unlocked=True)
    else:
        context.application.create_task(_open_folder_share(update, context, token, unlocked=True), update=update)
    return True


async def _open_share(update: Update, context, token: str, unlocked: bool = False) -> None:
    store: Store = context.bot_data["store"]
    rec = store.find_by_share_token(token)
    if rec is None:
        await update.message.reply_text("⚠️ This share link is invalid, expired, or has been revoked.")
        return
    if not unlocked and store.link_info(token)[0]:
        await _ask(update, "file", token)
        return
    try:
        await context.bot.copy_message(
            chat_id=update.effective_chat.id, from_chat_id=ARCHIVE_CHAT_ID, message_id=rec["message_id"]
        )
        store.count_open(token)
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


async def _open_folder_share(update: Update, context, token: str, unlocked: bool = False) -> None:
    store: Store = context.bot_data["store"]
    share = store.find_folder_share(token)
    if share is None:
        await update.message.reply_text("⚠️ This share link is invalid, expired, or has been revoked.")
        return
    if not unlocked and store.link_info(token)[0]:
        await _ask(update, "folder", token)
        return
    store.count_open(token)
    if share["once"]:
        store.revoke_folder_share(share["path"])
    ids = [f["message_id"] for f in store.tree_files(share["path"])]
    sent = await _send_files(context.bot, update.effective_chat.id, ids)
    await update.message.reply_text(f"📤 Sent {sent} file(s)." if sent else "📭 No files to send.")
