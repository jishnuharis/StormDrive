"""Constants and helpers shared by the Mini App routes."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from urllib.parse import parse_qsl
import re
import shutil
from collections import deque
from aiohttp import web
import mtproto
from config import DATA_DIR
from media import effective_type
from paths import normalize_path
from store import Store

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent.parent
STATIC = {
    "/": ("miniapp_page.html", "text/html; charset=utf-8"),
    "/app.js": ("miniapp_js", "text/javascript; charset=utf-8"),
    "/app.css": ("miniapp_style.css", "text/css; charset=utf-8"),
    "/preview.png": ("preview.png", "image/png"),
    "/fonts/code.woff2": ("fonts/code.woff2", "font/woff2"),
    "/pdf.min.mjs": ("pdf.min.mjs", "text/javascript; charset=utf-8"),
    "/pdf.worker.min.mjs": ("pdf.worker.min.mjs", "text/javascript; charset=utf-8"),
    # Inter, bundled so the page needs no third-party font host (the CSP allows only 'self').
    "/fonts/inter-400.woff2": ("fonts/inter-latin-400-normal.woff2", "font/woff2"),
    "/fonts/inter-600.woff2": ("fonts/inter-latin-600-normal.woff2", "font/woff2"),
    "/fonts/inter-700.woff2": ("fonts/inter-latin-700-normal.woff2", "font/woff2"),
}
INIT_DATA_MAX_AGE = 60 * 60  # seconds: reopen the drive from the bot after an hour
LINK_HOURS = 1
BOT_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # the Bot API cannot send bots more than this
PLAY_LIMIT = mtproto.WHOLE_LIMIT  # larger videos cannot be fetched whole, so they cannot play
STREAM_TTL = 10 * 60  # seconds a play link stays valid


def stream_cookie(mid: int) -> str:
    return f"sd_play_{mid}"
VIDEO_CACHE = DATA_DIR / "video-cache"
VIDEO_CACHE_KEEP = 3
MAX_QUERY = 200
MAX_BATCH = 200
MAX_BODY = 64 * 1024  # bytes
MAX_UPLOAD = 50 * 1000 * 1000  # the Bot API's limit for files a bot sends
LARGE_UPLOAD = 2000 * 1024 * 1024  # what a bot can send over MTProto


def max_upload() -> int:
    """The largest file the resumable upload accepts."""
    return LARGE_UPLOAD if mtproto.enabled() else MAX_UPLOAD


UPLOAD_FORM_ALLOWANCE = 1_000_000  # room for multipart headers around the file
SHARE_HOURS = (1, 24, 168)
SORTS = ("newest", "oldest", "alpha", "size", "smallest", "type", "modified")
FILTERS = ("all", "photo", "video", "document", "audio", "other")
# Folder colours and icons offered when a folder is created; anything else is refused.
FOLDER_COLORS = ("red", "purple", "blue", "yellow", "orange", "green")
FOLDER_ICONS = (
    "folder", "star", "photo", "audio", "document", "video", "heart", "bookmark",
    "flag", "tag", "lock", "key", "shield", "bell", "briefcase", "book",
    "graduation", "pencil", "clipboard", "calculator", "calendar", "clock", "mail", "chat",
    "phone", "camera", "music", "headphones", "mic", "film", "tv", "gamepad",
    "palette", "brush", "code", "terminal", "database", "cpu", "laptop", "globe",
    "map", "location", "plane", "car", "bike", "cart", "bag", "wallet",
    "money", "gift", "trophy", "medical", "fitness", "food", "coffee", "leaf",
    "tree", "sun", "moon", "bolt", "bulb", "rocket", "tools", "archive",
)


def valid_folder_color(color) -> bool:
    """A preset name, or a custom "#rrggbb" colour."""
    if not isinstance(color, str):
        return False
    return color in FOLDER_COLORS or re.fullmatch(r"#[0-9a-fA-F]{6}", color) is not None
PAGE_SIZE = 60
PAGE_MAX = 200
TYPE_GROUPS = {
    "photo": {"photo", "image"},
    "video": {"video"},
    "document": {"document", "code"},
    "audio": {"audio", "voice"},
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self'; "
        "img-src 'self' blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class RateLimiter:
    """Allows ``limit`` calls in any ``window`` seconds. Calls over the limit are refused."""

    def __init__(self, limit: int, window: float = 60.0):
        self.limit = limit
        self.window = window
        self._calls: deque[float] = deque()

    def allow(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        while self._calls and now - self._calls[0] > self.window:
            self._calls.popleft()
        if len(self._calls) >= self.limit:
            return False
        self._calls.append(now)
        return True


def verify_init_data(init_data: str, bot_token: str, owner_id: int,
                     max_age: int = INIT_DATA_MAX_AGE) -> bool:
    """True only if Telegram signed ``init_data`` for this bot and the owner opened it."""
    params = dict(parse_qsl(init_data or "", keep_blank_values=True))
    received = params.pop("hash", None)
    if not received:
        return False
    check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return False
    try:
        auth_date = int(params.get("auth_date", "0"))
        user = json.loads(params.get("user", "{}"))
    except (ValueError, TypeError, json.JSONDecodeError):
        return False
    if not isinstance(user, dict) or time.time() - auth_date > max_age:
        return False
    return user.get("id") == owner_id


def _file_json(rec: dict) -> dict:
    return {
        "id": rec["message_id"],
        "name": rec["filename"],
        "type": effective_type(rec),
        "size": rec.get("file_size"),
        "duration": rec.get("duration"),
        "stored_at": rec.get("stored_at"),
        "modified_at": rec.get("modified_at") or rec.get("stored_at"),
        "tags": [t for t in (rec.get("tags") or "").split(",") if t],
        "favourite": bool(rec.get("favourite")),
    }


def _bad(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


def _matches_filter(file_type: str, chosen: str) -> bool:
    if chosen in ("", "all"):
        return True
    if chosen == "other":
        return not any(file_type in group for group in TYPE_GROUPS.values())
    return file_type in TYPE_GROUPS.get(chosen, set())


def _smallest_first(files: list[dict]) -> list[dict]:
    """Smallest first, with unknown sizes at the end."""
    return sorted(files, key=lambda f: (f["size"] is None, f["size"] or 0))


def _by_type(files: list[dict]) -> list[dict]:
    """Grouped by file type, then A to Z."""
    return sorted(files, key=lambda f: (f["type"], f["name"].lower()))


def _last_changed(files: list[dict]) -> list[dict]:
    return sorted(files, key=lambda f: str(f["modified_at"]), reverse=True)


def _page_args(query) -> tuple[int, int, str]:
    """Offset, limit and type filter from the query string, checked."""
    try:
        offset = max(0, int(query.get("offset", "0")))
    except ValueError:
        offset = 0
    try:
        limit = min(PAGE_MAX, max(1, int(query.get("limit", str(PAGE_SIZE)))))
    except ValueError:
        limit = PAGE_SIZE
    chosen = query.get("type", "all")
    return offset, limit, chosen if chosen in FILTERS else "all"


def make_stream_token(mid: int, secret: str, now: float | None = None) -> str:
    expires = int((time.time() if now is None else now) + STREAM_TTL)
    sig = hmac.new(secret.encode(), f"{mid}:{expires}".encode(), hashlib.sha256).hexdigest()
    return f"{expires}.{sig}"


def check_stream_token(mid: int, token: str, secret: str, now: float | None = None) -> bool:
    try:
        expires_text, sig = token.split(".", 1)
        expires = int(expires_text)
    except (ValueError, AttributeError):
        return False
    if (time.time() if now is None else now) > expires:
        return False
    expected = hmac.new(secret.encode(), f"{mid}:{expires}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """(start, end) inclusive for a single byte range. None when there is no range.

    Raises ValueError for a range that cannot be served.
    """
    if not header:
        return None
    if not header.startswith("bytes=") or "," in header:
        raise ValueError("unsupported range")
    start_text, _, end_text = header[len("bytes="):].partition("-")
    if start_text == "":
        length = int(end_text)
        if length <= 0:
            raise ValueError("empty range")
        start, end = max(0, size - length), size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
        end = min(end, size - 1)
    if start < 0 or start > end or start >= size:
        raise ValueError("range out of bounds")
    return start, end


def _cache_file(mid: int) -> Path:
    return VIDEO_CACHE / f"{mid}.mp4"


def _trim_cache(keep: int = VIDEO_CACHE_KEEP) -> None:
    files = sorted(VIDEO_CACHE.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        old.unlink(missing_ok=True)


def _clean_name(raw, limit: int = 200) -> str | None:
    """A file or folder name from the page, or None if it cannot be used as one."""
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    if not name or len(name) > limit or "/" in name or name in (".", "..") \
            or any(ord(ch) < 32 for ch in name):
        return None
    return name


def _clean_tags(raw) -> list[str] | None:
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or len(raw) > 20:
        return None
    tags = set()
    for item in raw:
        if not isinstance(item, str):
            return None
        tag = item.strip().lstrip("#").lower()
        if len(tag) > 30 or "," in tag:
            return None
        if tag:
            tags.add(tag)
    return sorted(tags)


def _safe_path(raw: str | None) -> str | None:
    """A folder path from the page, or None if it is not a plain path."""
    if not isinstance(raw, str) or len(raw) > 300:
        return None
    parts = [p for p in raw.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return None
    return normalize_path(raw)


READ_PER_MINUTE = 600  # a folder page loads one thumbnail per file, so this must be generous
WRITE_PER_MINUTE = 60


def _folder_payload(store: Store, path: str, sort: str, chosen: str,
                    offset: int, limit: int) -> dict:
    """The JSON for one folder page. Blocking: call it through asyncio.to_thread."""
    totals = store.child_totals(path)
    folders = []
    styles = store.folder_styles()
    pins = set(store.pins())
    for name in store.list_subfolders(path):
        child = normalize_path(f"{path}/{name}")
        count, size = totals.get(child, (0, 0))
        style = styles.get(child, {})
        folders.append({"name": name, "path": child, "count": count, "size": size,
                        "color": style.get("color", ""), "icon": style.get("icon", "folder"), "pinned": child in pins})
    folders.sort(key=lambda f: f["name"].lower())
    if sort in ("size", "smallest"):
        folders.sort(key=lambda f: f["size"], reverse=sort == "size")
    matching = [_file_json(r) for r in store.list_files(path, sort="newest" if sort in ("smallest", "type") else sort)]
    matching = [f for f in matching if _matches_filter(f["type"], chosen)]
    if sort == "smallest":
        matching = _smallest_first(matching)
    elif sort == "type":
        matching = _by_type(matching)
    page = matching[offset:offset + limit]
    return {
        "path": path, "folders": folders, "files": page, "total": len(matching),
        "has_more": offset + limit < len(matching), "offset": offset,
    }


SESSIONS_DIR = DATA_DIR / "upload-sessions"  # resumable uploads in progress
UPLOAD_CHUNK_MAX = 4 * 1024 * 1024  # bytes per chunk request
SESSION_TTL = 24 * 3600  # seconds an unfinished upload is kept
SESSION_ID = re.compile(r"[0-9a-f]{24}")


def _session_dir(sid: str) -> Path | None:
    return SESSIONS_DIR / sid if SESSION_ID.fullmatch(sid or "") else None


def _load_session(sid: str) -> tuple[Path, dict] | None:
    folder = _session_dir(sid)
    if folder is None or not (folder / "meta.json").exists():
        return None
    try:
        return folder, json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _received_bytes(sid: str) -> int:
    folder = _session_dir(sid)
    try:
        return (folder / "data.bin").stat().st_size
    except (OSError, TypeError):
        return 0


def _new_session(sid: str, meta: dict) -> None:
    _sweep_sessions()
    folder = SESSIONS_DIR / sid
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (folder / "data.bin").touch()


def _sweep_sessions() -> None:
    """Remove unfinished uploads older than a day, and any folder that cannot be read."""
    if not SESSIONS_DIR.exists():
        return
    cutoff = time.time() - SESSION_TTL
    for folder in SESSIONS_DIR.iterdir():
        try:
            created = json.loads((folder / "meta.json").read_text(encoding="utf-8")).get("created", 0)
        except (OSError, ValueError, AttributeError):
            created = 0
        if created < cutoff:
            shutil.rmtree(folder, ignore_errors=True)


def _append_chunk(sid: str, offset: int, body: bytes) -> tuple[str, int]:
    """Append one chunk, but only at the position the file is already at. Returns (state, position)."""
    found = _load_session(sid)
    if found is None:
        return "gone", 0
    folder, meta = found
    current = _received_bytes(sid)
    if offset != current:
        return "conflict", current
    if current + len(body) > meta["size"]:
        return "too big", current
    with open(folder / "data.bin", "ab") as handle:
        handle.write(body)
    return "ok", current + len(body)


async def _read_capped(stream, cap: int) -> bytes | None:
    """Read a request body, or None if it is longer than ``cap``."""
    out = bytearray()
    while chunk := await stream.read(65536):
        out += chunk
        if len(out) > cap:
            return None
    return bytes(out)


def listing(records):
    return [_file_json(r) for r in records]
