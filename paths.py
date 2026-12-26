"""Virtual folder path helpers.

Paths are strings of the form ``Root/FolderA/SubfolderB``. ``Root`` is the
single top-level folder and is never stored with a trailing slash.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

ROOT = "Root"


def normalize_path(path: str | None) -> str:
    if not path:
        return ROOT
    path = path.strip().strip("/")
    if path in ("", ROOT):
        return ROOT
    if path.startswith(ROOT + "/"):
        path = path[len(ROOT) + 1:]
    parts = [p for p in path.split("/") if p]
    return ROOT if not parts else ROOT + "/" + "/".join(parts)


def parent_path(path: str | None) -> str:
    path = normalize_path(path)
    if path == ROOT:
        return ROOT
    return normalize_path(path.rsplit("/", 1)[0])


def child_path(parent: str | None, name: str) -> str:
    return normalize_path(f"{normalize_path(parent)}/{name}")


def format_breadcrumb(path: str | None) -> str:
    return normalize_path(path).replace("/", " › ")


def is_within(path: str | None, ancestor: str | None) -> bool:
    """True when ``path`` is ``ancestor`` itself or one of its descendants."""
    p = normalize_path(path)
    a = normalize_path(ancestor)
    return p == a or p.startswith(a + "/")


def now_ist_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")
