"""Where files that arrive in Inbox are moved, by type or by name.

Rules are checked in order and the first match wins. Name rules come first,
so a specific name can override a type. Files that match nothing stay in Inbox.
Edit these lists to change the defaults.
"""

from __future__ import annotations

from fnmatch import fnmatch

from paths import ROOT, child_path, normalize_path

# (glob on the file name, destination folder), for example
# ("*invoice*", "Root/Finance"). Empty by default.
NAME_RULES: list[tuple[str, str]] = []

# (stored file type, destination folder under Root)
TYPE_RULES: list[tuple[str, str]] = [
    ("document", "Documents"),
    ("image", "Media"),
    ("photo", "Media"),
    ("video", "Media"),
    ("audio", "Music"),
]


def route_inbox(filename: str, file_type: str, extra=()) -> str | None:
    """Return the folder an Inbox file should move to, or None to leave it."""
    name = (filename or "").lower()
    for pattern, folder in [*extra, *NAME_RULES]:  # rules added with /rule win
        if fnmatch(name, pattern.lower()):
            return normalize_path(folder)
    for kind, folder in TYPE_RULES:
        if file_type == kind:
            return child_path(ROOT, folder)
    return None
