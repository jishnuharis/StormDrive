"""Media helpers: type classification, MIME mapping, formatting and thumbnail rendering.

Pure functions where possible, so they can be tested without Telegram.
"""

from __future__ import annotations

import asyncio
import tempfile
import logging
import hashlib
import io
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------------------
# File type classification
# ---------------------------------------------------------------------------

EXT_TYPE_MAP = {
    # video
    ".mp4": "video", ".mkv": "video", ".mov": "video", ".avi": "video",
    ".webm": "video", ".flv": "video", ".m4v": "video", ".3gp": "video",
    ".ts": "video", ".mts": "video", ".m2ts": "video", ".vob": "video",
    ".wmv": "video", ".rm": "video", ".rmvb": "video", ".divx": "video",
    # audio
    ".mp3": "audio", ".m4a": "audio", ".flac": "audio", ".wav": "audio",
    ".ogg": "audio", ".opus": "audio", ".aac": "audio", ".wma": "audio",
    ".aiff": "audio", ".alac": "audio", ".mid": "audio", ".midi": "audio",
    ".amr": "audio", ".ape": "audio",
    # images
    ".jpg": "image", ".jpeg": "image", ".png": "image", ".gif": "image",
    ".webp": "image", ".bmp": "image", ".heic": "image", ".heif": "image",
    ".tiff": "image", ".tif": "image", ".svg": "image", ".ico": "image",
    ".raw": "image", ".cr2": "image", ".nef": "image", ".arw": "image",
    ".avif": "image",
    # documents
    ".pdf": "document", ".doc": "document", ".docx": "document",
    ".xls": "document", ".xlsx": "document", ".ppt": "document",
    ".pptx": "document", ".txt": "document", ".csv": "document",
    ".odt": "document", ".ods": "document", ".odp": "document",
    ".rtf": "document", ".md": "document", ".epub": "document",
    ".pages": "document", ".numbers": "document", ".key": "document",
    # archives
    ".zip": "archive", ".rar": "archive", ".7z": "archive",
    ".tar": "archive", ".gz": "archive", ".bz2": "archive",
    ".xz": "archive", ".zst": "archive", ".iso": "archive",
    ".tgz": "archive", ".tbz2": "archive",
    # apps / executables
    ".apk": "app", ".aab": "app", ".ipa": "app",
    ".exe": "app", ".msi": "app", ".dmg": "app", ".pkg": "app",
    ".deb": "app", ".rpm": "app", ".appimage": "app",
    # code / data
    ".json": "code", ".xml": "code", ".yaml": "code", ".yml": "code",
    ".html": "code", ".htm": "code", ".css": "code", ".js": "code",
    ".py": "code", ".java": "code", ".kt": "code", ".swift": "code",
    ".c": "code", ".cpp": "code", ".h": "code",
    ".sql": "code", ".sh": "code", ".bat": "code",
    # fonts
    ".ttf": "font", ".otf": "font", ".woff": "font", ".woff2": "font",
}

TYPE_EMOJI = {
    "video":    "🎬",
    "audio":    "🎵",
    "image":    "🖼️",
    "document": "📄",
    "archive":  "🗂️",
    "app":      "⚙️",
    "code":     "🧩",
    "font":     "🔤",
    "photo":    "🖼️",
    "voice":    "🎙",
    "sticker":  "🎴",
    "other":    "❓",
}


def classify_by_extension(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    return EXT_TYPE_MAP.get(ext, "other")


def effective_type(rec: dict) -> str:
    """Stored type, refined by extension when the stored type is generic."""
    stored = rec.get("type", "document")
    if stored != "document":
        return stored
    ext_type = classify_by_extension(rec.get("filename", ""))
    if ext_type != "other":
        return ext_type
    return stored


def file_type_emoji(file_type: str) -> str:
    return TYPE_EMOJI.get(file_type, "📄")


# ---------------------------------------------------------------------------
# MIME detection
# ---------------------------------------------------------------------------

MIME_TO_TYPE: dict[str, str] = {
    # video
    "video/mp4": "video", "video/x-matroska": "video", "video/quicktime": "video",
    "video/x-msvideo": "video", "video/webm": "video", "video/x-flv": "video",
    "video/3gpp": "video", "video/mpeg": "video", "video/x-ms-wmv": "video",
    # audio
    "audio/mpeg": "audio", "audio/mp4": "audio", "audio/flac": "audio",
    "audio/x-wav": "audio", "audio/wav": "audio", "audio/ogg": "audio",
    "audio/opus": "audio", "audio/aac": "audio", "audio/x-ms-wma": "audio",
    "audio/x-aiff": "audio", "audio/x-ape": "audio", "audio/midi": "audio",
    # images
    "image/jpeg": "image", "image/png": "image", "image/gif": "image",
    "image/webp": "image", "image/bmp": "image", "image/heic": "image",
    "image/heif": "image", "image/tiff": "image", "image/svg+xml": "image",
    "image/x-icon": "image", "image/avif": "image",
    # documents
    "application/pdf": "document",
    "application/msword": "document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "document",
    "application/vnd.ms-excel": "document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "document",
    "application/vnd.ms-powerpoint": "document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "document",
    "text/plain": "document", "text/csv": "document",
    "application/epub+zip": "document",
    "application/vnd.oasis.opendocument.text": "document",
    "application/vnd.oasis.opendocument.spreadsheet": "document",
    "application/vnd.oasis.opendocument.presentation": "document",
    # archives
    "application/zip": "archive", "application/x-rar-compressed": "archive",
    "application/x-7z-compressed": "archive", "application/x-tar": "archive",
    "application/gzip": "archive", "application/x-bzip2": "archive",
    "application/x-xz": "archive", "application/x-iso9660-image": "archive",
    "application/x-zstd": "archive",
    # apps
    "application/vnd.android.package-archive": "app",
    "application/x-apple-diskimage": "app",
    "application/x-msdownload": "app", "application/x-msi": "app",
    "application/x-debian-package": "app", "application/x-rpm": "app",
    "application/x-executable": "app", "application/x-elf": "app",
    # code / data
    "application/json": "code", "application/xml": "code",
    "text/xml": "code", "text/html": "code", "text/css": "code",
    "text/javascript": "code", "application/javascript": "code",
    "application/x-python-code": "code", "text/x-python": "code",
    "application/x-sh": "code", "text/x-shellscript": "code",
    "application/x-sqlite3": "code",
    # fonts
    "font/ttf": "font", "font/otf": "font", "font/woff": "font",
    "font/woff2": "font", "application/font-woff": "font",
}


def mime_to_type(mime: str | None) -> str | None:
    if not mime:
        return None
    mime = mime.lower().split(";")[0].strip()
    if mime in MIME_TO_TYPE:
        return MIME_TO_TYPE[mime]
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("text/"):
        return "document"
    if mime.startswith("font/"):
        return "font"
    return None


try:  # python-magic needs the libmagic system library
    import magic as _magic

    _magic.from_buffer(b"%PDF-1.4", mime=True)
    MAGIC_AVAILABLE = True
    MAGIC_WARNING = ""
except Exception as _exc:  # noqa: BLE001 - any failure means "no magic"
    _magic = None
    MAGIC_AVAILABLE = False
    MAGIC_WARNING = (
        "libmagic is not available, so content-based type detection is off. "
        "Documents fall back to extension detection. Install libmagic1 "
        f"(original error: {_exc})."
    )


def detect_mime(data: bytes) -> str | None:
    if not MAGIC_AVAILABLE or not data:
        return None
    try:
        return _magic.from_buffer(bytes(data), mime=True)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

def format_bytes(n) -> str:
    if n is None:
        return "unknown"
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def format_duration(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_uptime(seconds: int) -> str:
    d, r = divmod(int(seconds), 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def format_ago(seconds: int) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


# ---------------------------------------------------------------------------
# Thumbnails
# ---------------------------------------------------------------------------

log = logging.getLogger(__name__)

THUMB_SIZE = (320, 180)

_PLACEHOLDER_COLORS = {
    "video": (24, 95, 165),
    "audio": (15, 110, 86),
    "image": (133, 79, 39),
    "photo": (133, 79, 39),
    "document": (83, 74, 183),
    "archive": (95, 94, 90),
    "app": (153, 60, 29),
    "code": (99, 56, 6),
    "font": (101, 26, 60),
    "voice": (15, 110, 86),
    "sticker": (100, 100, 100),
    "other": (68, 68, 68),
}

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "DejaVuSans.ttf",
)


def _load_font(size: int):
    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _fit_cover(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Centre-crop to the target aspect ratio, then resize."""
    tw, th = size
    target = tw / th
    w, h = img.size
    if w / h > target:
        new_w = int(h * target)
        left = (w - new_w) // 2
        img = img.crop((left, 0, left + new_w, h))
    else:
        new_h = int(w / target)
        top = (h - new_h) // 2
        img = img.crop((0, top, w, top + new_h))
    return img.resize(size, Image.Resampling.LANCZOS)


def _placeholder(file_type: str, size: tuple[int, int]) -> Image.Image:
    colour = _PLACEHOLDER_COLORS.get(file_type, _PLACEHOLDER_COLORS["other"])
    img = Image.new("RGB", size, colour)
    draw = ImageDraw.Draw(img)
    label = (file_type or "other").capitalize()
    font = _load_font(16)
    bbox = draw.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(
        ((size[0] - tw) // 2 - bbox[0], (size[1] - th) // 2 - bbox[1]),
        label, font=font, fill=(255, 255, 255),
    )
    return img


def _draw_badge(img: Image.Image, text: str) -> Image.Image:
    font = _load_font(11)
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    pad = 6
    box_w = text_w + pad * 2
    box_h = text_h + pad * 2
    x2 = base.width - 8
    y2 = base.height - 8
    x1 = x2 - box_w
    y1 = y2 - box_h
    draw.rounded_rectangle([x1, y1, x2, y2], radius=4, fill=(0, 0, 0, 179))
    draw.text(
        (x1 + pad - bbox[0], y1 + pad - bbox[1]),
        text, font=font, fill=(255, 255, 255, 255),
    )
    return Image.alpha_composite(base, overlay).convert("RGB")


def render_thumbnail(
    image_bytes: bytes | None,
    file_type: str,
    duration: int | None,
    size: tuple[int, int] = THUMB_SIZE,
) -> bytes:
    """Return a JPEG thumbnail, with a duration badge when duration is given.

    Never raises on bad input: undecodable or missing image data falls back
    to a coloured placeholder carrying the type name.
    """
    img = None
    if image_bytes:
        try:
            with Image.open(io.BytesIO(image_bytes)) as src:
                src.load()
                img = _fit_cover(src.convert("RGB"), size)
        except Exception:
            img = None
    if img is None:
        img = _placeholder(file_type, size)
    if duration is not None:
        img = _draw_badge(img, format_duration(duration) or "0:00")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


SHEET_CELL = (240, 135)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    """Shorten ``text`` with an ellipsis until it fits ``max_width`` pixels."""
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…"


def render_contact_sheet(thumbs: list[bytes], cols: int, cell: tuple[int, int] = SHEET_CELL,
                         pad: int = 6, header: str = "", empty_text: str = "",
                         selected: set[int] | None = None) -> bytes:
    """Lay out thumbnails in a grid, numbered 1..N in reading order, as one JPEG.

    Cells whose index is in ``selected`` get a green border and a tick.

    ``header`` is drawn on a band across the top. ``empty_text`` is drawn in the
    middle when there are no thumbnails. The grid is kept close to 4:3 so that
    Telegram does not crop the sheet in chat. A thumbnail that cannot be decoded
    gets a placeholder, so one bad file never breaks the sheet.
    """
    rows = max(1, math.ceil(len(thumbs) / cols))
    band = 44 if header else 0
    width = cols * cell[0] + (cols + 1) * pad
    height = band + rows * cell[1] + (rows + 1) * pad
    canvas = Image.new("RGB", (width, height), (28, 28, 30))
    draw = ImageDraw.Draw(canvas)

    font = _load_font(22)

    if header:
        head_font = _load_font(20)
        draw.rectangle([0, 0, width, band], fill=(45, 45, 50))
        text = _fit_text(draw, header, head_font, width - 2 * pad)
        draw.text((pad + 2, 10), text, font=head_font, fill=(240, 240, 240))

    if not thumbs and empty_text:
        empty_font = _load_font(24)
        text = _fit_text(draw, empty_text, empty_font, width - 4 * pad)
        bbox = draw.textbbox((0, 0), text, font=empty_font)
        tx = (width - (bbox[2] - bbox[0])) // 2 - bbox[0]
        ty = band + (height - band) // 2 - (bbox[3] - bbox[1]) // 2 - bbox[1]
        draw.text((tx, ty), text, font=empty_font, fill=(200, 200, 205))

    for i, data in enumerate(thumbs):
        row, col = divmod(i, cols)
        x = pad + col * (cell[0] + pad)
        y = band + pad + row * (cell[1] + pad)
        try:
            with Image.open(io.BytesIO(data)) as src:
                img = _fit_cover(src.convert("RGB"), cell)
        except Exception:
            img = _placeholder("other", cell)
        canvas.paste(img, (x, y))
        picked = i in (selected or set())
        if picked:
            draw.rectangle([x, y, x + cell[0] - 1, y + cell[1] - 1], outline=(46, 204, 113), width=8)
        label = str(i + 1)
        bbox = draw.textbbox((0, 0), label, font=font)
        box_w = (bbox[2] - bbox[0]) + 16
        box_h = (bbox[3] - bbox[1]) + 12
        fill = (46, 204, 113) if picked else (0, 0, 0)
        draw.rounded_rectangle([x + 8, y + 8, x + 8 + box_w, y + 8 + box_h], radius=5, fill=fill)
        draw.text((x + 16 - bbox[0], y + 14 - bbox[1]), label, font=font, fill=(255, 255, 255))
        if picked:  # drawn as lines so it does not depend on a font having the glyph
            cx, cy = x + cell[0] - 28, y + 28
            draw.ellipse([cx - 18, cy - 18, cx + 18, cy + 18], fill=(46, 204, 113))
            draw.line([(cx - 9, cy), (cx - 2, cy + 8), (cx + 10, cy - 7)], fill=(255, 255, 255), width=5)
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def thumb_cache_path(cache_dir: Path, file_unique_id: str) -> Path:
    raw = str(file_unique_id or "")
    safe = re.sub(r"[^A-Za-z0-9_-]", "", raw)
    if not safe:
        safe = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    return Path(cache_dir) / f"{safe}.jpg"


async def fetch_thumbnail_bytes(bot, file_id: str, max_bytes: int = 1_000_000) -> bytes | None:
    """Download a thumbnail via getFile. Returns None on any failure or if too large."""
    try:
        tg_file = await bot.get_file(file_id)
        data = await tg_file.download_as_bytearray()
    except Exception:
        return None
    if len(data) > max_bytes:
        return None
    return bytes(data)


VIDEO_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # largest file the Bot API lets a bot download


async def video_frame(bot, file_id: str, file_size: int | None) -> bytes | None:
    """Grab one frame of a video with ffmpeg. None if too large or on any failure."""
    if file_size and file_size > VIDEO_DOWNLOAD_LIMIT:
        return None
    try:
        tg_file = await bot.get_file(file_id)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "video"
            await tg_file.download_to_drive(source)
            # One second in skips black openers; very short clips need the first frame.
            for seek in ("1", "0"):
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-v", "error", "-ss", seek, "-i", str(source),
                    "-frames:v", "1", "-vf", "scale=640:-2", "-f", "image2pipe", "-c:v", "mjpeg", "-",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    frame, _ = await asyncio.wait_for(proc.communicate(), 30)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
                    return None
                if frame:
                    return frame
    except Exception:
        log.warning("could not make a video thumbnail", exc_info=True)
    return None


__all__ = [
    "EXT_TYPE_MAP", "TYPE_EMOJI", "MIME_TO_TYPE", "THUMB_SIZE",
    "MAGIC_AVAILABLE", "MAGIC_WARNING",
    "classify_by_extension", "effective_type", "file_type_emoji",
    "mime_to_type", "detect_mime",
    "format_bytes", "format_duration", "format_uptime", "format_ago",
    "render_thumbnail", "render_contact_sheet", "SHEET_CELL", "thumb_cache_path", "fetch_thumbnail_bytes", "video_frame",
]
