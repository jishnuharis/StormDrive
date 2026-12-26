"""One-time import of the legacy metadata.json into the SQLite store."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from paths import IST, normalize_path
from store import Store


def _to_ist_iso(value: str | None) -> str | None:
    """Convert a stored timestamp to IST ISO format.

    Naive timestamps were written as UTC by the old bot, so they are treated as UTC.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).isoformat(timespec="seconds")


def _to_size(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def migrate_from_json(json_path: str | Path, store: Store) -> int:
    """Import records from ``json_path`` into ``store``.

    Returns the number of records newly inserted. Safe to run repeatedly:
    existing message ids are skipped. The original file is copied to
    ``<stem>.pre-sqlite.bak.json`` before anything is read, and never modified.
    """
    json_path = Path(json_path)
    if not json_path.exists():
        return 0
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0

    backup = json_path.with_name(json_path.stem + ".pre-sqlite.bak.json")
    if not backup.exists():
        shutil.copy2(json_path, backup)

    inserted = 0
    for key, item in data.items():
        if not isinstance(item, dict):
            continue
        try:
            message_id = int(key)
        except (TypeError, ValueError):
            continue
        rec = {
            "message_id": message_id,
            "filename": item.get("filename") or f"file_{message_id}",
            "folder": normalize_path(item.get("folder")),
            "type": item.get("type") or "document",
            "stored_at": _to_ist_iso(item.get("stored_at")),
            "file_size": _to_size(item.get("file_size")),
            "favourite": bool(item.get("favourite", False)),
            "share_token": item.get("share_token") or None,
            "share_expires_at": None,
        }
        if store.add_file_if_absent(rec):
            inserted += 1
    return inserted
