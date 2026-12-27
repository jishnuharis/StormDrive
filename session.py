"""Per-user state and the helpers every screen uses."""

from __future__ import annotations

import logging

from config import OWNER_ID
from telegram import InlineKeyboardMarkup, Update
from telegram.error import BadRequest, RetryAfter

log = logging.getLogger(__name__)

INBOX = "Root/Inbox"
user_state: dict[int, dict] = {}


def fresh_state() -> dict:
    return {
        "mode": "browse", "path": "Root", "page": 0, "cpage": 0, "sort": "newest",
        "multi": False, "selected": set(), "card_msgs": [],
        "children": [], "view_ids": [], "src_ids": [], "src_folder": None,
        "pending": None, "pending_data": None,
        "results": [], "rtitle": "", "rextra": None, "rpage": 0,
        "rq": "", "rdays": 0, "rhere": None,
        "ret": "list", "storage": "Root", "schildren": [], "tpage": 0,
        "undo": None, "recents": [], "tags": [], "prompt_ids": [],
    }


def st_for(uid: int) -> dict:
    return user_state.setdefault(uid, fresh_state())


def owner_only(update: Update) -> bool:
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


async def render(ctx, query, chat_id: int, text: str, kb: InlineKeyboardMarkup) -> int | None:
    """Show a screen and return the ID of the message that holds it."""
    if query is not None:
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=kb)
            return getattr(query.message, "message_id", None)
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return getattr(query.message, "message_id", None)
            log.warning("edit failed, sending a new message: %s", exc)
    msg = await ctx.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=kb)
    return getattr(msg, "message_id", None)


async def send_prompt(ctx, query, chat_id: int, st: dict, text: str, kb: InlineKeyboardMarkup) -> None:
    """Show a text prompt and remember it, so it can be removed once answered."""
    st["prompt_ids"] = [await render(ctx, query, chat_id, text, kb)]


def _remember(st: dict, *messages) -> None:
    st.setdefault("prompt_ids", []).extend(getattr(m, "message_id", None) for m in messages)


async def clear_prompt(ctx, chat_id: int, st: dict, reply) -> None:
    """Delete the prompt, any error replies and the owner's answer."""
    _remember(st, reply)
    for mid in st.get("prompt_ids", []):
        if mid is None:
            continue
        try:
            await ctx.bot.delete_message(chat_id=chat_id, message_id=mid)
        except Exception:
            log.info("could not delete prompt message %s", mid)
    st["prompt_ids"] = []


async def _upsert(bot, chat_id: int, message_id: int | None, text: str, kb=None) -> int:
    """Edit a running status message, or send it if that is not possible."""
    if message_id is not None:
        try:
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id,
                                        parse_mode="HTML", reply_markup=kb)
            return message_id
        except RetryAfter:
            return message_id  # the next file's edit carries the newer count
        except Exception as exc:
            log.info("status could not be edited: %s", exc)
    msg = await bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=kb)
    return msg.message_id
