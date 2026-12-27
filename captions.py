"""Caption shortcuts for uploads.

A caption that starts with a folder path sets where the file goes, and any
``#tag`` words in it become tags:

    /College/CN #exam              -> folder College/CN, tag exam
    /College/CN notes.pdf #exam    -> the same, and the file is named notes.pdf

Any other caption is left alone and is still used as the file name.
"""

from __future__ import annotations

from paths import normalize_path


def parse_caption(caption: str | None) -> tuple[str | None, list[str], str]:
    """Return ``(folder, tags, name)``.

    ``folder`` is None when the caption has no folder shortcut. ``name`` is
    the caption text that is left once shortcuts are removed, or the whole
    caption when there is no shortcut.
    """
    text = (caption or "").strip()
    if not text.startswith("/"):
        return None, [], text
    first, _, rest = text.partition(" ")
    segments = [s for s in first.split("/") if s]
    if not segments or any(s in (".", "..") for s in segments):
        return None, [], text
    folder = normalize_path(first)
    tags: list[str] = []
    words: list[str] = []
    for token in rest.split():
        if token.startswith("#") and len(token) > 1:
            tags.append(token[1:].lower())
        else:
            words.append(token)
    return folder, sorted(set(tags)), " ".join(words)
