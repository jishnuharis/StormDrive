"""Browse view: a contact-sheet photo of the page with one button per file.

The file buttons open a file (or select it while multi-select is on), and the
folder, sort and control buttons sit around them. Paging, sorting and folder
moves edit the same message, so each place has one browser message in the chat.
"""

from __future__ import annotations

from dbthread import db

import asyncio
import io
import logging
import math

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup, InputMediaPhoto
from telegram.error import BadRequest

from parts import download_edges
from config import THUMB_DIR
from media import (
    SHEET_CELL,
    effective_type,
    fetch_thumbnail_bytes,
    format_bytes,
    render_contact_sheet,
    render_thumbnail,
    thumb_cache_path,
    preview_image,
    TIMED_TYPES,
)
from paths import child_path, normalize_path
from views import NEXT_SORT, SORTS, esc, favourites_first, file_label, nav_row, undo_rows

log = logging.getLogger(__name__)

SHEET_COLS = 3
SHEET_PER_PAGE = SHEET_COLS * 4
FOLDER_COLS = 2
NAME_LIMIT = 28
FOLDER_LABEL_LIMIT = 24
CAPTION_LIMIT = 1000


def _short(name: str, limit: int = NAME_LIMIT) -> str:
    return name if len(name) <= limit else name[: limit - 1] + "…"


def _source_path(rec: dict):
    """Cache file for the raw picture behind a card (not the finished card)."""
    return thumb_cache_path(THUMB_DIR, f"{rec.get('file_unique_id') or rec['message_id']}-src")


def _save_source(path, data: bytes) -> None:
    try:
        path.write_bytes(data)
    except OSError:
        log.warning("could not write thumbnail cache %s", path.name)


async def _source_bytes(bot, rec: dict) -> bytes | None:
    """The clean picture or frame for ``rec``, or None if there is none."""
    path = _source_path(rec)
    source = None
    try:
        if path.exists():
            source = path.read_bytes()
    except OSError:
        pass
    if source is None and rec.get("thumb_file_id"):
        source = await fetch_thumbnail_bytes(bot, rec["thumb_file_id"])
        if source is not None:
            _save_source(path, source)
    return source


async def _cell_bytes(bot, rec: dict) -> bytes:
    """Draw the bot's card: the picture with its overlays, so renames show."""
    source = await _source_bytes(bot, rec)
    return render_thumbnail(source, effective_type(rec), rec.get("duration"), size=SHEET_CELL,
                            name=rec.get("filename") or "", file_size=rec.get("file_size"))


def needs_preview(rec: dict) -> bool:
    """True for files we can draw a picture for when Telegram sent none."""
    if rec.get("thumb_file_id"):
        return False
    kind = effective_type(rec)
    return kind in ("video", "audio") or (
        kind == "document" and (rec.get("filename") or "").lower().endswith(".pdf"))


def needs_duration(rec: dict) -> bool:
    """True for music, voice notes and videos whose length is not known yet."""
    return rec.get("duration") is None and effective_type(rec) in TIMED_TYPES


async def make_preview(bot, rec: dict, file_id: str, store=None) -> bool:
    """Save a picture if the file has none, and its length if ``store`` is given and it is unknown."""
    found: dict = {}
    fetch = None
    if getattr(store, "get_parts", None) and store.get_parts(rec["message_id"]):
        fetch = lambda target: download_edges(store, rec["message_id"], target, rec["file_size"])
    data = await preview_image(bot, file_id, rec.get("file_size"), effective_type(rec),
                               rec.get("message_id"), found, fetch)
    if store is not None and found and needs_duration(rec):
        rec["duration"] = found["duration"]
        await db(store.update_file, rec["message_id"], duration=found["duration"])
    if data is None or rec.get("thumb_file_id"):
        return False
    _save_source(_source_path(rec), data)
    return True


def sheet_page(items: list, page: int) -> tuple[list, int, int]:
    total_pages = max(1, math.ceil(len(items) / SHEET_PER_PAGE))
    page = max(0, min(page, total_pages - 1))
    return items[page * SHEET_PER_PAGE:(page + 1) * SHEET_PER_PAGE], page, total_pages


def _caption(path: str, chunk: list[dict], page: int, total_pages: int, total_files: int, st: dict) -> str:
    summary = f"📄 {total_files} file(s)"
    size = sum(rec.get("file_size") or 0 for rec in chunk)
    if size:
        summary += f" · 📦 {format_bytes(size)} on this page"
    if total_pages > 1:
        summary += f" · page {page + 1} of {total_pages}"
    lines = [f"📂 <b>{esc(path)}</b>", esc(summary), esc(SORTS[st["sort"]])]
    if not chunk:
        lines.append("📭 No files here yet.")
    elif st.get("multi"):
        lines.append("☑️ Tap files to select, then press Done.")
    else:
        lines.append("👇 Tap a file to open it. Numbers match the pictures.")
    return "\n".join(lines)[:CAPTION_LIMIT]


def _keyboard(store, path: str, folders: list[str], chunk: list[dict],
              page: int, total_pages: int, st: dict) -> InlineKeyboardMarkup:
    multi = bool(st.get("multi"))
    selected = st.get("selected", set())
    rows: list[list[B]] = undo_rows(st)

    folder_buttons = []
    for idx, name in enumerate(folders):
        count = store.tree_file_count(child_path(path, name))
        folder_buttons.append(B(f"📁 {_short(name, FOLDER_LABEL_LIMIT)} ({count})", callback_data=f"cd:{idx}"))
    for i in range(0, len(folder_buttons), FOLDER_COLS):
        rows.append(folder_buttons[i:i + FOLDER_COLS])

    for number, rec in enumerate(chunk, start=1):
        mid = rec["message_id"]
        if multi:
            rows.append([B(file_label(rec, True, mid in selected, number), callback_data=f"sel:{mid}")])
        else:
            rows.append([B(file_label(rec, number=number), callback_data=f"fi:{mid}")])

    nav = nav_row(page, total_pages, prefix="cp")
    if nav:
        rows.append(nav)

    if multi:
        rows.append([B(f"✅ Done ({len(selected)} selected)", callback_data="sel:done"),
                     B("✖ Exit select", callback_data="sel:off")])
        if chunk:
            rows.append([B("🔲 Select / clear page", callback_data="sel:all")])
    else:
        rows.append([B(SORTS[st["sort"]], callback_data=f"sort:{NEXT_SORT[st['sort']]}"),
                     B("☑️ Select", callback_data="sel:on")])
        if chunk:
            rows.append([B(f"📤 Get this page ({len(chunk)})", callback_data="pgget")])
        rows.append([B("➕ New folder", callback_data="newf")])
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
    folders = await db(store.list_subfolders, path)
    files = await db(store.list_files, path, sort=st["sort"])
    files = favourites_first(files, st["sort"])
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
    picked: set[int] = set()
    if st.get("multi"):
        picked = {i for i, rec in enumerate(chunk) if rec["message_id"] in st.get("selected", set())}
    photo = render_contact_sheet(list(thumbs), SHEET_COLS, header=header, empty_text=empty, selected=picked)
    caption = _caption(path, chunk, page, total_pages, len(files), st)
    keyboard = await db(_keyboard, store, path, folders, chunk, page, total_pages, st)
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
