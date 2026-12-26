"""Browse view: a folder page is one contact-sheet photo with its files numbered.

The caption lists the page's files, the number buttons open them (or select
them while multi-select is on), and the folder, sort and control buttons sit
below. Paging, sorting and folder moves edit the same message, so each place
has one browser message in the chat.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup, InputMediaPhoto
from telegram.error import BadRequest

from config import THUMB_DIR
from media import (
    SHEET_CELL,
    effective_type,
    fetch_thumbnail_bytes,
    file_type_emoji,
    format_bytes,
    format_duration,
    render_contact_sheet,
    render_thumbnail,
    thumb_cache_path,
)
from paths import child_path, normalize_path
from views import NEXT_SORT, SORTS, esc

log = logging.getLogger(__name__)

SHEET_COLS = 3
SHEET_PER_PAGE = SHEET_COLS * 4
BUTTONS_PER_ROW = 6
FOLDER_COLS = 2
NAME_LIMIT = 28
CAPTION_NAME_LIMIT = 26
FOLDER_LABEL_LIMIT = 24
CAPTION_LIMIT = 1000


def _short(name: str, limit: int = NAME_LIMIT) -> str:
    return name if len(name) <= limit else name[: limit - 1] + "…"


async def _cell_bytes(bot, rec: dict) -> bytes:
    """Return a cell-sized JPEG thumbnail for ``rec``, using the disk cache when possible."""
    cache_key = f"{rec.get('file_unique_id') or rec['message_id']}-cell"
    path = thumb_cache_path(THUMB_DIR, cache_key)
    try:
        if path.exists():
            return path.read_bytes()
    except OSError:
        pass
    source = None
    if rec.get("thumb_file_id"):
        source = await fetch_thumbnail_bytes(bot, rec["thumb_file_id"])
    jpeg = render_thumbnail(source, effective_type(rec), rec.get("duration"), size=SHEET_CELL)
    try:
        path.write_bytes(jpeg)
    except OSError:
        log.warning("could not write thumbnail cache for %s", cache_key)
    return jpeg


def sheet_page(items: list, page: int) -> tuple[list, int, int]:
    total_pages = max(1, math.ceil(len(items) / SHEET_PER_PAGE))
    page = max(0, min(page, total_pages - 1))
    return items[page * SHEET_PER_PAGE:(page + 1) * SHEET_PER_PAGE], page, total_pages


def _row(i: int, rec: dict, st: dict) -> str:
    """One line of the quoted list: number, name, then size and duration."""
    multi = bool(st.get("multi"))
    selected = rec["message_id"] in st.get("selected", set())
    mark = ("☑️ " if selected else "⬜ ") if multi else ""
    fav = "⭐ " if rec.get("favourite") else ""
    icon = file_type_emoji(effective_type(rec))
    name = esc(_short(rec["filename"], CAPTION_NAME_LIMIT))
    parts = [format_bytes(rec.get("file_size"))]
    if rec.get("duration"):
        parts.append(format_duration(rec["duration"]))
    details = " · ".join(p for p in parts if p)
    return f"{mark}{fav}{i}. {icon} {name} <i>({esc(details)})</i>"


def _caption(path: str, chunk: list[dict], page: int, total_pages: int, total_files: int, st: dict) -> str:
    summary = f"{total_files} file(s)"
    if total_pages > 1:
        summary += f" · page {page + 1} of {total_pages}"
    head = [f"📂 <b>{esc(path)}</b>", f"{esc(summary)} · {esc(SORTS[st['sort']])}"]
    if not chunk:
        return "\n".join(head + ["No files here yet."])[:CAPTION_LIMIT]

    rows = [_row(i, rec, st) for i, rec in enumerate(chunk, start=1)]
    foot = "Tap ⬜ boxes to select, then press Done." if st.get("multi") else "Tap a number to open a file."
    # Drop trailing rows only if the caption would exceed Telegram's limit.
    while rows:
        block = "<blockquote>" + "\n".join(rows) + "</blockquote>"
        text = "\n".join(head + [block, foot])
        if len(text) <= CAPTION_LIMIT:
            return text
        rows.pop()
    return "\n".join(head + [foot])


def _keyboard(store, path: str, folders: list[str], chunk: list[dict],
              page: int, total_pages: int, st: dict) -> InlineKeyboardMarkup:
    multi = bool(st.get("multi"))
    selected = st.get("selected", set())
    rows: list[list[B]] = []

    folder_buttons = []
    for idx, name in enumerate(folders):
        count = store.tree_file_count(child_path(path, name))
        folder_buttons.append(B(f"📁 {_short(name, FOLDER_LABEL_LIMIT)} ({count})", callback_data=f"cd:{idx}"))
    for i in range(0, len(folder_buttons), FOLDER_COLS):
        rows.append(folder_buttons[i:i + FOLDER_COLS])

    number_row: list[B] = []
    for i, rec in enumerate(chunk, start=1):
        mid = rec["message_id"]
        if multi:
            label = f"✅ {i}" if mid in selected else str(i)
            button = B(label, callback_data=f"sel:{mid}")
        else:
            button = B(str(i), callback_data=f"fi:{mid}")
        number_row.append(button)
        if len(number_row) == BUTTONS_PER_ROW:
            rows.append(number_row)
            number_row = []
    if number_row:
        rows.append(number_row)

    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(B("◀", callback_data=f"cp:{page - 1}"))
        nav.append(B(f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(B("▶", callback_data=f"cp:{page + 1}"))
        rows.append(nav)

    if multi:
        rows.append([B(f"✅ Done ({len(selected)} selected)", callback_data="sel:done"),
                     B("✖ Exit select", callback_data="sel:off")])
    else:
        rows.append([B(SORTS[st["sort"]], callback_data=f"sort:{NEXT_SORT[st['sort']]}"),
                     B("☑️ Select", callback_data="sel:on")])
        second = [B("🔍 Search here", callback_data="sh:here")]
        if path != "Root":
            second.append(B("⚙️ Folder options", callback_data="finfo"))
        rows.append(second)

    bottom = []
    if path != "Root":
        bottom.append(B("⬆️ Up", callback_data="up"))
    bottom.append(B("🏠 Main menu", callback_data="menu"))
    rows.append(bottom)
    return InlineKeyboardMarkup(rows)


async def build_browse(bot, store, st: dict) -> tuple[bytes, str, InlineKeyboardMarkup]:
    """Build the photo, caption and keyboard for the current folder and page.

    Also refreshes ``st['children']`` (folder order, used by ``cd:``) and
    ``st['view_ids']`` so the other handlers see the same ordering.
    """
    path = normalize_path(st["path"])
    folders = store.list_subfolders(path)
    files = store.list_files(path, sort=st["sort"])
    files = [f for f in files if f.get("favourite")] + [f for f in files if not f.get("favourite")]
    st["children"] = folders
    st["view_ids"] = [f["message_id"] for f in files]

    chunk, page, total_pages = sheet_page(files, st.get("cpage", 0))
    st["cpage"] = page
    thumbs = await asyncio.gather(*(_cell_bytes(bot, rec) for rec in chunk))
    header = f"{path}  ·  {len(files)} file(s)  ·  {len(folders)} folder(s)"
    if total_pages > 1:
        header += f"  ·  page {page + 1}/{total_pages}"
    if not chunk and folders:
        empty = f"No files here. Open a folder below ({len(folders)})."
    else:
        empty = "This folder is empty."
    photo = render_contact_sheet(list(thumbs), SHEET_COLS, header=header, empty_text=empty)
    caption = _caption(path, chunk, page, total_pages, len(files), st)
    keyboard = _keyboard(store, path, folders, chunk, page, total_pages, st)
    return photo, caption, keyboard


async def clear_cards(bot, chat_id: int, st: dict) -> None:
    for mid in st.get("card_msgs", []):
        try:
            await bot.delete_message(chat_id=chat_id, message_id=mid)
        except Exception:
            pass
    st["card_msgs"] = []


async def show_browse(bot, chat_id: int, store, st: dict, query=None) -> None:
    """Show the browse view as one photo message.

    When ``query`` is None, or it came from the existing sheet, the sheet is
    edited in place. From any other message (for example the main menu), the
    old sheet and that message are removed and a fresh sheet is sent below.
    """
    photo, caption, keyboard = await build_browse(bot, store, st)
    sheet_id = (st.get("card_msgs") or [None])[0]
    on_sheet = query is None or bool(getattr(query.message, "photo", None))
    if sheet_id is not None and on_sheet:
        try:
            await bot.edit_message_media(
                chat_id=chat_id, message_id=sheet_id,
                media=InputMediaPhoto(media=io.BytesIO(photo), caption=caption, parse_mode="HTML"),
                reply_markup=keyboard,
            )
            return
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            log.info("sheet could not be edited, sending a new one: %s", exc)
        except Exception:
            log.exception("sheet edit failed, sending a new one")

    await clear_cards(bot, chat_id, st)
    if query is not None and getattr(query, "message", None) is not None:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=query.message.message_id)
        except Exception:
            pass
    msg = await bot.send_photo(
        chat_id=chat_id, photo=io.BytesIO(photo), caption=caption,
        parse_mode="HTML", reply_markup=keyboard,
    )
    st["card_msgs"] = [msg.message_id]
