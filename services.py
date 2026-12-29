"""Operations shared by the bot and the Mini App.

Each function is one complete action, with the rules that apply to it, so the bot and the
Mini App cannot drift apart. They are blocking (they use the store): call them through
dbthread.db, or asyncio.to_thread, from async code.
"""

from __future__ import annotations

import asyncio
import logging

from telegram.error import BadRequest, RetryAfter

from dbthread import db
from store import Store

log = logging.getLogger(__name__)


class ServiceError(Exception):
    """A rule was broken. ``message`` is safe to show the person; ``status`` is an HTTP code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def trash_files(store: Store, ids: list[int]) -> list[int]:
    """Move each live file to Trash. Returns the ids that were moved."""
    trashed = []
    for mid in ids:
        rec = store.get_file(mid)
        if rec is None or rec.get("deleted_at"):
            continue
        store.trash_file(mid)
        trashed.append(mid)
    return trashed


def trash_folder(store: Store, path: str) -> list[int]:
    """Move a folder and everything in it to Trash. Returns the ids that were moved."""
    return store.trash_folder_tree(path)


def restore_one(store: Store, mid: int) -> bool:
    return bool(store.restore_file(mid))


def share_file(store: Store, mid, hours: int, once: bool) -> str:
    """Create a share link for one file and return its token."""
    rec = store.get_file(mid) if isinstance(mid, int) and not isinstance(mid, bool) else None
    if rec is None or rec.get("deleted_at"):
        raise ServiceError("That file no longer exists.", 404)
    return store.create_share(mid, hours, once)


def share_folder(store: Store, path: str, hours: int, once: bool) -> str:
    """Create a share link for a folder and its subfolders, and return its token. The root cannot be shared."""
    if path == "Root" or not store.folder_exists(path):
        raise ServiceError("That folder cannot be shared.", 404)
    return store.create_folder_share(path, hours, once)


def revoke_file_share(store: Store, mid: int) -> None:
    store.revoke_share_token(mid)


def revoke_folder_share(store: Store, path: str) -> None:
    store.revoke_folder_share(path)


async def _delete_message(bot, chat_id: int, mid: int) -> bool:
    """True once the message is gone from the archive group."""
    for _ in range(3):
        try:
            await bot.delete_message(chat_id=chat_id, message_id=mid)
            return True
        except RetryAfter as exc:
            wait = exc.retry_after
            await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 1)
        except BadRequest as exc:
            if "message to delete not found" in str(exc).lower():
                return True
            break
        except Exception:
            break
    log.warning("could not delete archive message %s", mid)
    return False


async def delete_forever(bot, chat_id: int, store: Store, ids: list[int]) -> tuple[list[int], list[int]]:
    """Delete trashed files for good. Returns (deleted, kept).

    A file whose message Telegram will not delete stays in Trash, so it is not lost track of.
    """
    deleted, kept = [], []
    for mid in ids:
        rec = await db(store.get_file, mid)
        if rec is None or not rec.get("deleted_at"):
            continue
        ids_in_group = [part for part, _size in await db(store.get_parts, mid)] or [mid]
        if all([await _delete_message(bot, chat_id, part) for part in ids_in_group]):
            await db(store.hard_delete_file, mid)
            deleted.append(mid)
        else:
            kept.append(mid)
    return deleted, kept


def delete_report(deleted: int, kept: int) -> str:
    text = f"🗑 Deleted {deleted} file(s) for good."
    if kept:
        text += f" {kept} could not be deleted from Telegram and stayed in Trash."
    return text[:190]
