"""Operations shared by the bot and the Mini App.

Each function is one complete action, with the rules that apply to it, so the bot and the
Mini App cannot drift apart. They are blocking (they use the store): call them through
dbthread.db, or asyncio.to_thread, from async code.
"""

from __future__ import annotations

from store import Store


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
