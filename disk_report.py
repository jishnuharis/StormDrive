"""Renders the /disk dashboard as a PNG from a plain dict of figures.

Drawing only: gathering the numbers is the caller's job, so this module has
no Telegram or database dependencies.
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

from media import format_bytes

SCALE = 2
W = 520 * SCALE
CANVAS_H = 4000 * SCALE  # generous; the image is cropped to the drawn height

BG = (15, 17, 23)
CARD = (22, 27, 38)
ACCENT = (99, 102, 241)
TEAL = (34, 211, 238)
AMBER = (251, 191, 36)
GREEN = (34, 197, 94)
RED = (239, 68, 68)
TEXT1 = (226, 232, 240)
TEXT2 = (148, 163, 184)
TEXT3 = (75, 85, 99)
DIVIDER = (31, 35, 51)
VIOLET = (167, 139, 250)
DOT_COLORS = [ACCENT, TEAL, AMBER, GREEN, (236, 72, 153), (251, 146, 60)]

PAD = 14 * SCALE
GAP = 8 * SCALE
R = 8 * SCALE

def _u(n: int) -> int:
    return n * SCALE


def _load_font(size: int, bold: bool = False):
    candidates = [
        f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf",
        f"/usr/share/fonts/truetype/liberation/LiberationSans-{'Bold' if bold else 'Regular'}.ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size * SCALE)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size * SCALE)
    except TypeError:
        return ImageFont.load_default()


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


def _bar_spans(count: int, strip_x: int, strip_w: int) -> list[tuple[int, int]]:
    """Horizontal extent of each bar in the storage strip.

    Bars are capped in width and centred in their slot, so a few days of
    history never stretch into one wide block.
    """
    if count <= 0:
        return []
    slot = max(strip_w // count, _u(4))
    bar_w = min(_u(14), slot - _u(2))
    spans = []
    for i in range(count):
        x1 = strip_x + i * slot + (slot - bar_w) // 2
        spans.append((x1, x1 + bar_w))
    return spans


def render_disk_report(data: dict | None) -> bytes:
    """Return the report as PNG bytes. Missing keys fall back to safe defaults."""
    d = data or {}
    used = _as_int(d.get("used_disk"))
    total = _as_int(d.get("total_disk"))
    free = _as_int(d.get("free_disk"))
    tg_total = _as_int(d.get("tg_total"))
    unknown = _as_int(d.get("unknown_count"))
    file_count = _as_int(d.get("file_count"))
    type_counts: dict = d.get("type_counts") or {}
    type_sizes: dict = d.get("type_sizes") or {}
    top5 = list(d.get("top5") or [])[:5]
    db_files = list(d.get("db_files") or [])
    health = list(d.get("backup_health") or [])
    ages = list(d.get("backup_ages") or [])
    history = list(d.get("size_history") or [])

    f10 = _load_font(10)
    f11 = _load_font(11)
    f12 = _load_font(12)
    f14 = _load_font(14, bold=True)
    f20 = _load_font(20, bold=True)

    img = Image.new("RGB", (W, CANVAS_H), BG)
    draw = ImageDraw.Draw(img)

    def rrect(x1, y1, x2, y2, r=R, fill=CARD):
        draw.rounded_rectangle([x1, y1, x2, y2], radius=r, fill=fill)

    def text(x, y, s, font=f10, fill=TEXT2):
        draw.text((x, y), s, font=font, fill=fill)

    def right_text(x_right, y, s, font=f10, fill=TEXT2):
        width = int(draw.textlength(s, font=font))
        draw.text((x_right - width, y), s, font=font, fill=fill)

    cy = PAD

    # Header
    h = _u(54)
    rrect(PAD, cy, W - PAD, cy + h)
    text(PAD + _u(14), cy + _u(10), "Disk report", font=f20, fill=TEXT1)
    text(PAD + _u(14), cy + _u(34), str(d.get("vol_dir", "")), font=f10, fill=TEXT3)
    pill = str(d.get("uptime") or "n/a")
    pill_text = f"up {pill}" if pill != "n/a" else "uptime n/a"
    pw = int(draw.textlength(pill_text, font=f11)) + _u(16)
    rrect(W - PAD - pw - _u(4), cy + _u(12), W - PAD - _u(4), cy + _u(32), r=_u(10), fill=(30, 27, 60))
    text(W - PAD - pw + _u(4), cy + _u(16), pill_text, font=f11, fill=VIOLET)
    cy += h + GAP

    # Stat cards
    h = _u(70)
    cw = (W - PAD * 2 - GAP * 2) // 3
    tg_label = format_bytes(tg_total) + (f" +{unknown} unknown" if unknown else "")
    stats = [
        ("Volume used", format_bytes(used), f"of {format_bytes(total)}"),
        ("Telegram file size", tg_label, f"{file_count} files"),
        ("RAM usage", str(d.get("ram_str") or "n/a"), "bot process"),
    ]
    for i, (label, value, sub) in enumerate(stats):
        x = PAD + i * (cw + GAP)
        rrect(x, cy, x + cw, cy + h)
        text(x + _u(10), cy + _u(9), label, font=f10, fill=TEXT3)
        text(x + _u(10), cy + _u(24), value, font=f14, fill=TEXT1)
        text(x + _u(10), cy + _u(46), sub, font=f10, fill=TEXT3)
    cy += h + GAP

    # Disk usage bar
    h = _u(58)
    rrect(PAD, cy, W - PAD, cy + h)
    pct = (used / total * 100) if total else 0
    bar_color = GREEN if pct < 70 else (AMBER if pct < 90 else RED)
    text(PAD + _u(12), cy + _u(9), f"Disk usage: {pct:.0f}% full, {format_bytes(free)} free", fill=TEXT3)
    bx, by = PAD + _u(12), cy + _u(26)
    bw, bh = W - PAD * 2 - _u(24), _u(8)
    rrect(bx, by, bx + bw, by + bh, r=_u(4), fill=DIVIDER)
    fill_w = max(_u(4), int(bw * min(pct, 100) / 100))
    rrect(bx, by, bx + fill_w, by + bh, r=_u(4), fill=bar_color)
    text(bx, by + _u(14), "0", font=f10, fill=TEXT3)
    text(bx + bw // 2 - _u(10), by + _u(14), format_bytes(total // 2), font=f10, fill=TEXT3)
    right_text(bx + bw, by + _u(14), format_bytes(total), font=f10, fill=TEXT3)
    cy += h + GAP

    # File types
    rows = (len(type_counts) + 1) // 2
    h = (36 + 20 * (rows + 1)) * SCALE
    rrect(PAD, cy, W - PAD, cy + h)
    text(PAD + _u(12), cy + _u(9), f"File types: {file_count} total", fill=TEXT3)
    if type_counts:
        order = sorted(type_counts.items(), key=lambda kv: -type_sizes.get(kv[0], 0))
        total_known = sum(type_sizes.values()) or 1
        total_files = sum(type_counts.values()) or 1
        seg_x = PAD + _u(12)
        bar_w = W - PAD * 2 - _u(24)
        for idx, (t, _cnt) in enumerate(order):
            seg_w = max(_u(2), int(bar_w * type_sizes.get(t, 0) / total_known))
            rrect(seg_x, cy + _u(24), seg_x + seg_w, cy + _u(30), r=_u(3), fill=DOT_COLORS[idx % len(DOT_COLORS)])
            seg_x += seg_w
        half = (len(order) + 1) // 2
        ry = cy + _u(38)
        for idx, (t, cnt) in enumerate(order):
            col_x = PAD + _u(12) if idx < half else W // 2 + _u(10)
            row_y = ry + (idx % half) * _u(20)
            colour = DOT_COLORS[idx % len(DOT_COLORS)]
            draw.ellipse([col_x, row_y + _u(4), col_x + _u(7), row_y + _u(11)], fill=colour)
            text(col_x + _u(14), row_y, str(t).capitalize(), font=f11, fill=TEXT2)
            sz = type_sizes.get(t)
            size_str = f"  {format_bytes(sz)}" if sz else ""
            pct_str = f"{sz / total_known * 100:.0f}%" if sz else f"{cnt / total_files * 100:.0f}%"
            text(col_x + _u(14) + _u(72), row_y, f"{cnt} ({pct_str}){size_str}", font=f11, fill=TEXT1)
    else:
        text(PAD + _u(12), cy + _u(38), "No files stored yet.", font=f11, fill=TEXT2)
    cy += h + GAP

    # Top 5 largest
    if top5:
        h = (30 + 19 * len(top5)) * SCALE
        rrect(PAD, cy, W - PAD, cy + h)
        text(PAD + _u(12), cy + _u(9), "Top 5 largest files", fill=TEXT3)
        for idx, (name, size) in enumerate(top5):
            fy = cy + _u(26) + idx * _u(19)
            name = str(name)
            name = name if len(name) <= 42 else name[:41] + "\u2026"
            text(PAD + _u(12), fy, name, font=f10, fill=TEXT2)
            right_text(W - PAD - _u(12), fy, format_bytes(size or 0), font=f10, fill=ACCENT)
        cy += h + GAP

    # Trash, duplicates, sharing, organisation
    if "trash_count" in d:
        lines = [
            ("Trash", f"{_as_int(d.get('trash_count'))} files, {format_bytes(_as_int(d.get('trash_size')))}, "
                      f"{_as_int(d.get('trash_soon'))} due within 7 days"),
            ("Duplicates", f"{_as_int(d.get('dup_count'))} extra copies, {format_bytes(_as_int(d.get('dup_size')))}"),
            ("Active links", f"{_as_int(d.get('file_links'))} file, {_as_int(d.get('folder_links'))} folder"),
            ("Organised", f"{_as_int(d.get('tagged'))} tagged, {_as_int(d.get('noted'))} with notes, "
                          f"{_as_int(d.get('pinned'))} pinned folders"),
        ]
        h = (30 + 19 * len(lines)) * SCALE
        rrect(PAD, cy, W - PAD, cy + h)
        text(PAD + _u(12), cy + _u(9), "Archive details", fill=TEXT3)
        for idx, (label, value) in enumerate(lines):
            ly = cy + _u(26) + idx * _u(19)
            text(PAD + _u(12), ly, label, font=f10, fill=TEXT2)
            right_text(W - PAD - _u(12), ly, value, font=f10, fill=TEXT1)
        cy += h + GAP

    # Oldest / newest
    h = _u(64)
    rrect(PAD, cy, W - PAD, cy + h)
    half_w = (W - PAD * 2 - GAP) // 2
    for side, (label, item) in enumerate([("Oldest file", d.get("oldest")), ("Newest file", d.get("newest"))]):
        x = PAD if side == 0 else PAD + half_w + GAP
        text(x + _u(10), cy + _u(9), label, font=f10, fill=TEXT3)
        if item:
            date, name = item[0], str(item[1])
            text(x + _u(10), cy + _u(24), str(date), font=f12, fill=TEXT1)
            name = name if len(name) <= 28 else name[:27] + "\u2026"
            text(x + _u(10), cy + _u(42), name, font=f10, fill=TEXT3)
        else:
            text(x + _u(10), cy + _u(24), "n/a", font=f12, fill=TEXT3)
    cy += h + GAP

    # Database files
    if db_files:
        h = (28 + 19 * len(db_files)) * SCALE
        rrect(PAD, cy, W - PAD, cy + h)
        text(PAD + _u(12), cy + _u(9), f"Database files: last save {d.get('last_save_str', 'n/a')}", fill=TEXT3)
        my = cy + _u(26)
        for idx, (name, size) in enumerate(db_files):
            live = idx == 0
            text(PAD + _u(12), my, str(name), font=f11, fill=TEXT1 if live else TEXT3)
            right_text(W - PAD - _u(12), my, format_bytes(size), font=f11, fill=ACCENT if live else TEXT3)
            my += _u(19)
        cy += h + GAP

    # Backup health
    h = _u(80)
    rrect(PAD, cy, W - PAD, cy + h)
    text(PAD + _u(12), cy + _u(9), "Backup health", fill=TEXT3)
    slots = max(len(health), 1)
    pill_w = (W - PAD * 2 - _u(24) - GAP * (slots - 1)) // slots
    for i, status in enumerate(health):
        bx2 = PAD + _u(12) + i * (pill_w + GAP)
        colour = GREEN if status == "ok" else (RED if status == "corrupt" else TEXT3)
        bg2 = (20, 30, 20) if status == "ok" else (30, 20, 20)
        rrect(bx2, cy + _u(34), bx2 + pill_w, cy + _u(54), r=_u(6), fill=bg2)
        dot_x = bx2 + pill_w // 2 - _u(4)
        draw.ellipse([dot_x, cy + _u(40), dot_x + _u(8), cy + _u(48)], fill=colour)
        age = str(ages[i]) if i < len(ages) else "empty"
        text(bx2 + (pill_w - int(draw.textlength(age, font=f10))) // 2, cy + _u(22), age, font=f10, fill=TEXT3)
    ok_count = health.count("ok")
    bad = health.count("corrupt")
    saved = ok_count + bad
    if not saved:
        summary = "No backups yet. Tap Back up now."
    else:
        summary = f"{ok_count} of {saved} saved backups healthy, newest on the left"
        if bad:
            summary += f", {bad} corrupt"
    text(PAD + _u(12), cy + _u(58), summary, font=f10, fill=TEXT3)
    cy += h + GAP

    # Storage over time (optional)
    if history:
        h = _u(90)
        rrect(PAD, cy, W - PAD, cy + h)
        text(PAD + _u(12), cy + _u(9), "Storage over time", fill=TEXT3)
        values = [_as_int(v) for _label, v in history][-30:]
        peak = max(values) or 1
        strip_x, strip_bottom = PAD + _u(12), cy + h - _u(20)
        strip_w = W - PAD * 2 - _u(24)
        for (x1, x2), v in zip(_bar_spans(len(values), strip_x, strip_w), values):
            bar_h = max(_u(2), int((_u(44)) * v / peak))
            draw.rectangle([x1, strip_bottom - bar_h, x2, strip_bottom], fill=ACCENT)
        first_label = str(history[-min(len(history), 30)][0])
        text(strip_x, cy + h - _u(14), first_label, font=f10, fill=TEXT3)
        right_text(W - PAD - _u(12), cy + h - _u(14), str(history[-1][0]), font=f10, fill=TEXT3)
        cy += h + GAP

    # Footer
    db_path_env = d.get("db_path_env")
    if db_path_env:
        footer = f"DB_PATH {db_path_env}"
        footer_colour = GREEN
    else:
        footer = "DB_PATH not set: data may not be on the volume"
        footer_colour = RED
    text(PAD + _u(4), cy + _u(10), footer, font=f10, fill=footer_colour)
    right_text(W - PAD - _u(4), cy + _u(10), str(d.get("timestamp", "")), font=f10, fill=TEXT3)
    cy += _u(28)

    final = img.crop((0, 0, W, cy + PAD))
    buf = io.BytesIO()
    final.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


__all__ = ["render_disk_report", "W"]
