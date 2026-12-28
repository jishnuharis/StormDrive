"""Per-user state and the helpers every screen uses."""

from __future__ import annotations

import json
import logging
import os

from config import DATA_DIR, OWNER_ID
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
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


STATE_FILE = DATA_DIR / "session.json"
_saved = ""


def _packed(st: dict) -> dict:
    out = dict(st)
    out["selected"] = sorted(st.get("selected") or ())
    # Screens reload each result by ID, so only the IDs need to be kept.
    out["results"] = [{"message_id": r["message_id"]} for r in st.get("results") or []]
    if st.get("rextra"):
        out["rextra"] = [[[b.text, b.callback_data] for b in row] for row in st["rextra"]]
    return out


def _unpacked(data: dict) -> dict:
    st = fresh_state()
    st.update(data)
    st["selected"] = set(data.get("selected") or ())
    if data.get("rextra"):
        st["rextra"] = [[InlineKeyboardButton(text, callback_data=cb) for text, cb in row]
                        for row in data["rextra"]]
    return st


def save_state() -> None:
    """Write the menu state to disk if it changed. A problem here never stops the bot."""
    global _saved
    try:
        text = json.dumps({str(uid): _packed(st) for uid, st in user_state.items()})
        if text == _saved:
            return
        part = STATE_FILE.with_suffix(".part")
        part.write_text(text, encoding="utf-8")
        os.replace(part, STATE_FILE)
        _saved = text
    except Exception:
        log.warning("could not save the menu state", exc_info=True)


def load_state() -> None:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        user_state.update({int(uid): _unpacked(st) for uid, st in data.items()})
    except FileNotFoundError:
        return
    except Exception:
        log.warning("could not read the saved menu state", exc_info=True)


def stop_state() -> None:
    save_state()


async def save_state_handler(update, context) -> None:
    save_state()


async def drop_prompt(update, context) -> None:
    if update.effective_user and update.effective_user.id in user_state:
        user_state[update.effective_user.id]["pending"] = None


def owner_only(update: Update) -> bool:
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


async def render(ctx, query, chat_id: int, text: str, kb: InlineKeyboardMarkup) -> int | None:
    """Show a screen and return the ID of the message that holds it."""
    if query is not None:
        message = getattr(query, "message", None)
        if message is not None and getattr(message, "photo", None):
            # A photo (the browse sheet, for one) has no text to edit. Remove it, so the screen
            # does not sit above a stale copy, and send the screen as a text message.
            try:
                await ctx.bot.delete_message(chat_id=chat_id, message_id=message.message_id)
            except Exception:
                log.info("could not remove the message that was replaced")
        else:
            try:
                await query.edit_message_text(text, parse_mode="HTML", reply_markup=kb)
                return getattr(message, "message_id", None)
            except BadRequest as exc:
                if "not modified" in str(exc).lower():
                    return getattr(message, "message_id", None)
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
