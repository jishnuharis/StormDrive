"""Text and keyboard builders. Emoji match the original bot's UI."""

from __future__ import annotations

from datetime import datetime, timedelta

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup

from config import IST, PAGE_SIZE, TRASH_DAYS
from media import effective_type, file_type_emoji, format_bytes, format_duration
from paths import format_breadcrumb, normalize_path, now_ist_iso
from timeline import bounds_for

SORTS = {"newest": "🕐 Newest", "oldest": "🕑 Oldest", "alpha": "🔤 A→Z", "size": "📦 Largest"}
NEXT_SORT = {"newest": "oldest", "oldest": "alpha", "alpha": "size", "size": "newest"}


def esc(text) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def back_menu_rows() -> list[list[B]]:
    return [[B("🏠 Main menu", callback_data="menu")]]


def paginate(items: list, page: int, size: int = PAGE_SIZE) -> tuple[list, int, int]:
    total_pages = max(1, (len(items) + size - 1) // size)
    page = max(0, min(page, total_pages - 1))
    chunk = items[page * size:(page + 1) * size]
    return chunk, page, total_pages


def favourites_first(files: list[dict], sort: str) -> list[dict]:
    """Favourites lead, except when sorting by size, where the order is the point."""
    if sort == "size":
        return files
    return sorted(files, key=lambda f: not f.get("favourite"))


def undo_rows(st: dict) -> list[list[B]]:
    undo = st.get("undo")
    if not undo:
        return []
    what = f"{len(undo['ids'])} file(s)" if undo["ids"] else "folder"
    return [[B(f"↩️ Undo delete ({what})", callback_data="undo")]]


def nav_row(page: int, total_pages: int, prefix: str = "pg") -> list[B]:
    if total_pages <= 1:
        return []
    row = []
    if total_pages > 2 and page > 0:
        row.append(B("⏮", callback_data=f"{prefix}:0"))
    if page > 0:
        row.append(B("◀", callback_data=f"{prefix}:{page - 1}"))
    row.append(B(f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        row.append(B("▶", callback_data=f"{prefix}:{page + 1}"))
    if total_pages > 2 and page < total_pages - 1:
        row.append(B("⏭", callback_data=f"{prefix}:{total_pages - 1}"))
    return row


def file_label(rec: dict, multi: bool = False, selected: bool = False, number: int = 0) -> str:
    mark = ("✅ " if selected else "⬜ ") if multi else ""
    fav = "⭐ " if rec.get("favourite") else ""
    icon = file_type_emoji(effective_type(rec))
    num = f"{number}. " if number else ""
    return f"{mark}{num}{fav}{icon} {rec['filename']}"[:60]


def main_menu(pins: list[str] | None = None, pin_page: int = 0) -> InlineKeyboardMarkup:
    shown, pin_page, pin_pages = paginate(pins or [], pin_page, 6)
    pinned = [B(f"📌 {p.rsplit('/', 1)[-1]}"[:30], callback_data=f"pin:{i}")
              for i, p in enumerate(shown, start=pin_page * 6)]
    pin_rows = [pinned[i:i + 2] for i in range(0, len(pinned), 2)]
    pin_nav = nav_row(pin_page, pin_pages, prefix="pp")
    if pin_nav:
        pin_rows.append(pin_nav)
    return InlineKeyboardMarkup(pin_rows + [
        [B("📂 Browse", callback_data="m:browse"), B("📥 Store", callback_data="m:store")],
        [B("📋 Recent", callback_data="m:recent"), B("⭐ Favourites", callback_data="m:favs")],
        [B("🔍 Search", callback_data="m:search"), B("🗂 By type", callback_data="m:bytype")],
        [B("✏️ Rename", callback_data="m:rename"), B("➖ Delete", callback_data="m:delete")],
        [B("📨 Inbox", callback_data="m:inbox"), B("🗑 Trash", callback_data="m:trash")],
        [B("📊 Stats", callback_data="m:stats"), B("📦 Storage Explorer", callback_data="m:storage")],
        [B("🔖 Tags", callback_data="m:tags"), B("🧹 Duplicates", callback_data="m:dupes")],
        [B("🕒 Timeline", callback_data="m:timeline"), B("💾 Disk report", callback_data="m:disk")],
    ])


def home_text(store) -> str:
    count, size = store.totals()
    folders = len(store.all_folder_paths()) - 1
    now = datetime.now(IST).strftime("%d %b %Y, %I:%M %p")
    return (
        "📦 <b>Archive Vault</b>\n\n"
        f"📄 Files: <b>{count:,}</b>\n"
        f"📁 Folders: <b>{max(folders, 0):,}</b>\n"
        f"💾 Stored: <b>{format_bytes(size)}</b>\n\n"
        "📂 One place for everything you want to keep.\n"
        "🔐 Private Vault\n\n"
        f"🕐 {now} IST\n\n"
        "Choose an action:"
    )


def listing(store, st: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Folder listing for browse, store, move, copy, rename, delete and select modes."""
    path = normalize_path(st["path"])
    mode = st["mode"]
    folders = store.list_subfolders(path)
    files = store.list_files(path, sort=st["sort"])
    files = favourites_first(files, st["sort"])
    st["children"] = folders
    st["view_ids"] = [f["message_id"] for f in files]

    entries: list[tuple[str, object]] = [("folder", n) for n in folders] + [("file", f) for f in files]
    chunk, page, total_pages = paginate(entries, st.get("page", 0))
    st["page"] = page

    rows: list[list[B]] = []
    selected = st.get("selected", set())
    multi = mode == "browse" and st.get("multi")
    for kind, item in chunk:
        if kind == "folder":
            idx = folders.index(item)
            count = store.tree_file_count(normalize_path(f"{path}/{item}"))
            rows.append([B(f"📁 {item} ({count})", callback_data=f"cd:{idx}")])
        else:
            rec = item
            mid = rec["message_id"]
            if multi:
                rows.append([B(file_label(rec, True, mid in selected), callback_data=f"sel:{mid}")])
            elif mode == "browse":
                rows.append([B(file_label(rec), callback_data=f"fi:{mid}")])
            elif mode == "rename":
                rows.append([B(file_label(rec), callback_data=f"ren:{mid}")])
            elif mode == "delete":
                rows.append([B(file_label(rec), callback_data=f"delq:{mid}")])
            else:  # store / move / copy / movefolder show files without acting on them
                rows.append([B(file_label(rec), callback_data="noop")])

    nav = nav_row(page, total_pages)
    if nav:
        rows.append(nav)

    top: list[list[B]] = []
    header_lines = []
    if mode == "store":
        top.append([B("📥 Store files here", callback_data="stoh")])
        header_lines.append("📨 Send files now. Captions become the file names.")
    elif mode == "move":
        top.append([B(f"📂 Move {len(st.get('src_ids', []))} file(s) here", callback_data="act:here")])
    elif mode == "copy":
        top.append([B(f"📋 Copy {len(st.get('src_ids', []))} file(s) here", callback_data="act:here")])
    elif mode == "movefolder":
        src = st.get("src_folder", "")
        if path != normalize_path(src) and not path.startswith(normalize_path(src) + "/"):
            top.append([B("📁 Move folder here", callback_data="act:here")])
    elif mode == "rename":
        if path != "Root":
            top.append([B("✏️ Rename this folder", callback_data="rdir")])
        header_lines.append("✏️ Tap a file to rename it, or open a folder.")
    elif mode == "delete":
        if path != "Root":
            top.append([B("🗑 Delete this folder and everything in it", callback_data="dtree")])
        header_lines.append("🗑 Tap a file to move it to Trash, or open a folder.")

    if mode in ("store", "move", "copy"):
        st["recents"] = [p for p in store.recent_folders() if p != path]
        for i, p in enumerate(st["recents"]):
            top.append([B(f"🕘 {format_breadcrumb(p)}"[:60], callback_data=f"rf:{i}")])

    if mode in ("store", "browse", "move", "copy", "movefolder"):
        top.append([B("➕ New folder", callback_data="newf")])
    bottom = [B("🏠 Main menu", callback_data="menu")]
    if path != "Root":
        bottom.insert(0, B("⬆️ Up", callback_data="up"))

    kb = InlineKeyboardMarkup(undo_rows(st) + rows + top + [bottom])
    titles = {
        "browse": "📂 Browse", "store": "📥 Store", "move": "📂 Move to", "copy": "📋 Copy to",
        "movefolder": "📁 Move folder to", "rename": "✏️ Rename", "delete": "🗑 Delete",
    }
    count_line = f"📁 {len(folders)} folder(s) · 📄 {len(files)} file(s)"
    lines = [f"<b>{esc(titles.get(mode, '📂 Browse'))}</b>: {esc(format_breadcrumb(path))}", esc(count_line)]
    lines.extend(esc(x) for x in header_lines)
    if not folders and not files:
        lines.append("<i>This folder is empty.</i>")
    return "\n".join(lines), kb


def file_panel(rec: dict, siblings: list[int] | None = None) -> tuple[str, InlineKeyboardMarkup]:
    mid = rec["message_id"]
    fav = rec.get("favourite")
    expires = rec.get("share_expires_at")
    live = rec.get("share_token") and (not expires or expires > now_ist_iso())
    share = "Active 🔗" if live else "Off"
    icon = file_type_emoji(effective_type(rec))
    lines = [
        f"{icon} <b>{esc(rec['filename'])}</b>",
        "",
        f"📦 {format_bytes(rec.get('file_size'))}",
    ]
    if rec.get("duration"):
        lines.append(f"⏱ {format_duration(rec['duration'])}")
    lines += [
        f"📁 {esc(format_breadcrumb(rec['folder']))}",
        f"🗓 {esc((rec.get('stored_at') or 'unknown')[:16].replace('T', ' '))}",
        f"{'⭐ Favourite' if fav else '☆ Not marked'}",
        f"🔗 Share link: {share}",
    ]
    step: list[B] = []
    if siblings and len(siblings) > 1 and mid in siblings:
        at = siblings.index(mid)
        if at > 0:
            step.append(B("⏪ Previous", callback_data=f"fi:{siblings[at - 1]}"))
        step.append(B(f"{at + 1}/{len(siblings)}", callback_data="noop"))
        if at < len(siblings) - 1:
            step.append(B("Next ⏩", callback_data=f"fi:{siblings[at + 1]}"))
    if rec.get("tags"):
        lines.append("🔖 " + esc(" ".join(f"#{t}" for t in rec["tags"].split(","))))
    if rec.get("note"):
        lines.append(f"📝 {esc(rec['note'])}")
    kb = InlineKeyboardMarkup(([step] if step else []) + [
        [B("📤 Retrieve", callback_data=f"get:{mid}"),
         B("☆ Unfavourite" if fav else "⭐ Favourite", callback_data=f"fav:{mid}:{0 if fav else 1}")],
        [B("✏️ Rename", callback_data=f"ren:{mid}"), B("🏷 Set type", callback_data=f"typ:{mid}")],
        [B("📋 Copy", callback_data=f"cpy:{mid}"), B("🔀 Move", callback_data=f"mov:{mid}")],
        [B("🔖 Tags", callback_data=f"tag:{mid}"), B("📝 Note", callback_data=f"note:{mid}")],
        [B("📂 Open folder", callback_data=f"of:{mid}"), B("🔗 Share", callback_data=f"share:{mid}")],
        [B("🗑 Move to Trash", callback_data=f"del:{mid}")],
        [B("◀ Back", callback_data="back"), B("🏠 Main menu", callback_data="menu")],
    ])
    return "\n".join(lines), kb


def results_view(title: str, mids_or_recs: list, st: dict, page_key: str = "rp",
                 extra_top: list | None = None) -> tuple[str, InlineKeyboardMarkup]:
    chunk, page, total_pages = paginate(mids_or_recs, st.get("rpage", 0))
    st["rpage"] = page
    rows = [[B(file_label(r), callback_data=f"fi:{r['message_id']}")] for r in chunk]
    nav = nav_row(page, total_pages, prefix=page_key)
    if nav:
        rows.append(nav)
    controls = list(extra_top or [])
    controls.append([B("🏠 Main menu", callback_data="menu")])
    text = f"<b>{esc(title)}</b>\n📄 {len(mids_or_recs)} file(s)"
    if not mids_or_recs:
        text += "\n<i>Nothing to show.</i>"
    return text, InlineKeyboardMarkup(undo_rows(st) + rows + controls)


def timeline_menu(store, now, page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    quick = []
    for key in ("t", "w"):
        title, start, end = bounds_for(key, now)
        quick.append(B(f"{title} ({len(store.stored_between(start, end))})", callback_data=f"tl:{key}"))
    rows = [quick]
    months = store.stored_months()
    shown, page, total_pages = paginate(months, page, 12)
    month_buttons = [
        B(f"{datetime.strptime(month, '%Y-%m').strftime('%b %Y')} ({count})", callback_data=f"tl:m:{month}")
        for month, count in shown
    ]
    rows += [month_buttons[i:i + 2] for i in range(0, len(month_buttons), 2)]
    nav = nav_row(page, total_pages, prefix="tlm")
    if nav:
        rows.append(nav)
    text = "🕒 <b>Timeline</b>\nChoose when files were stored."
    if not months:
        text += "\n<i>No files stored yet.</i>"
    return text, InlineKeyboardMarkup(rows + back_menu_rows())


def stats_text(store) -> str:
    lines = ["📊 <b>Archive Statistics</b>", ""]
    count, size = store.totals()
    lines.append(f"📄 Total: <b>{count}</b> file(s), {format_bytes(size)}")
    paths = sorted(store.all_folder_paths() - {"Root"})
    if not paths:
        lines.append("<i>No folders yet.</i>")
    for path in paths:
        depth = path.count("/") - 1
        name = path.rsplit("/", 1)[-1]
        direct = store.direct_file_count(path)
        tree = store.tree_file_count(path)
        suffix = f" ({tree} total)" if tree != direct else ""
        lines.append(f"{'    ' * depth}📁 {esc(name)}: {direct} file(s){suffix}")
    root = store.direct_file_count("Root")
    if root:
        lines.insert(3, f"📂 Root: {root} file(s)")
    return "\n".join(lines)


def trash_text(items: list[dict]) -> str:
    if not items:
        return "🗑 <b>Trash</b>\n<i>Trash is empty.</i>"
    return (f"🗑 <b>Trash</b>\n{len(items)} file(s). Items are removed for good after "
            f"{TRASH_DAYS} days.")


def trash_markup(items: list[dict], st: dict) -> InlineKeyboardMarkup:
    chunk, page, total_pages = paginate(items, st.get("tpage", 0))
    st["tpage"] = page
    rows = []
    for rec in chunk:
        mid = rec["message_id"]
        gone = datetime.fromisoformat(rec["deleted_at"]) + timedelta(days=TRASH_DAYS)
        left = max(0, (gone - datetime.now(IST)).days + 1)
        rows.append([B(f"⏳ {left}d · {file_label(rec)}"[:50], callback_data="noop")])
        rows.append([B("♻️ Restore", callback_data=f"trs:{mid}"), B("🗑 Delete now", callback_data=f"trd:{mid}")])
    nav = nav_row(page, total_pages, prefix="tp")
    if nav:
        rows.append(nav)
    if items:
        rows.append([B("🗑 Empty trash now", callback_data="trempty")])
    rows.append([B("🏠 Main menu", callback_data="menu")])
    return InlineKeyboardMarkup(rows)


def storage_text(store, path: str) -> tuple[str, InlineKeyboardMarkup]:
    path = normalize_path(path)
    sizes = store.type_sizes(path)
    lines = [f"📦 <b>Storage</b>: {esc(format_breadcrumb(path))}", ""]
    if sizes:
        for t in sorted(sizes, key=lambda x: -sizes[x]):
            if sizes[t] > 0:
                lines.append(f"{file_type_emoji(t)} {t.capitalize()}: {format_bytes(sizes[t])}")
    else:
        lines.append("<i>No sized files here.</i>")
    rows = []
    subs = store.list_subfolders(path)
    folder_sizes = sorted(
        ((n, store.tree_size(normalize_path(f"{path}/{n}"))) for n in subs), key=lambda x: -x[1]
    )
    if folder_sizes:
        lines.append("")
        lines.append("📁 <b>Folders</b>")
        for name, sz in folder_sizes:
            lines.append(f"📁 {esc(name)}: {format_bytes(sz)}")
            rows.append([B(f"📁 {name} ({format_bytes(sz)})", callback_data=f"sc:{subs.index(name)}")])
    nav = []
    if path != "Root":
        nav.append(B("⬆️ Up", callback_data="scup"))
    nav.append(B("🏠 Main menu", callback_data="menu"))
    rows.append(nav)
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def type_menu(prefix: str, extra_cb: str | None = None) -> InlineKeyboardMarkup:
    types = ["video", "image", "document", "audio", "archive", "app", "code", "font"]
    rows = [[B(f"{file_type_emoji(t)} {t.capitalize()}", callback_data=f"{prefix}:{t}")] for t in types]
    if extra_cb:
        rows.append([B("◀ Back", callback_data=extra_cb)])
    rows.append([B("🏠 Main menu", callback_data="menu")])
    return InlineKeyboardMarkup(rows)


def bytype_menu() -> tuple[str, InlineKeyboardMarkup]:
    return "🗂 <b>Browse by type</b>\nChoose a type.", type_menu("bt", extra_cb="menu")


def multi_panel(recs: list[dict]) -> tuple[str, InlineKeyboardMarkup]:
    names = "\n".join(f"{file_type_emoji(effective_type(r))} {esc(r['filename'])}" for r in recs[:15])
    more = f"\n...and {len(recs) - 15} more" if len(recs) > 15 else ""
    text = f"☑️ <b>{len(recs)} file(s) selected</b>\n\n{names}{more}"
    kb = InlineKeyboardMarkup([
        [B("📤 Retrieve all", callback_data="mb:get"), B("⭐ Favourite", callback_data="mb:fav")],
        [B("📋 Copy", callback_data="mb:copy"), B("🔀 Move", callback_data="mb:move")],
        [B("✏️ Rename pattern", callback_data="mb:ren"), B("🏷 Set type", callback_data="mb:type")],
        [B("🔖 Add tags", callback_data="mb:tag"), B("🗑 Move to Trash", callback_data="mb:del")],
        [B("◀ Back", callback_data="sel:back"), B("🏠 Main menu", callback_data="menu")],
    ])
    return text, kb


EXPIRY_CHOICES = (("1 hour", 1), ("1 day", 24), ("7 days", 168))


def expiry_markup(prefix: str, back: str) -> InlineKeyboardMarkup:
    """Buttons with callback data ``<prefix>:<hours>:<once>``."""
    return InlineKeyboardMarkup([
        [B(f"⏱ {label}", callback_data=f"{prefix}:{hours}:0") for label, hours in EXPIRY_CHOICES],
        [B("1️⃣ One-time (valid 7 days)", callback_data=f"{prefix}:168:1")],
        [B("◀ Back", callback_data=back), B("🏠 Main menu", callback_data="menu")],
    ])


def share_text(name: str, link: str, expires_at: str | None, once: bool, what: str = "this one file") -> str:
    until = (expires_at or "")[:16].replace("T", " ") or "you revoke it"
    use = "It works once." if once else "It can be used until it expires."
    return (f"🔗 <b>Share link for</b> {esc(name)}\n\n{esc(link)}\n\n"
            f"Anyone with this link can receive {what}.\n⏱ Expires: {esc(until)}\n{use}")


def share_markup(revoke: str, back: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [B("❌ Revoke link", callback_data=revoke)],
        [B("◀ Back", callback_data=back), B("🏠 Main menu", callback_data="menu")],
    ])


def confirm_markup(yes: str, no: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[B("✅ Yes, delete", callback_data=yes), B("❌ Cancel", callback_data=no)]])
