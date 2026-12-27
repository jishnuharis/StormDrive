"""Mini App: the drive, opened from inside Telegram.

The bot keeps polling as before. A small web server runs in the same process
on the port Railway provides (``PORT``) and serves one page, its script and
stylesheet, and a JSON API.

Security:
- Every API call must carry the sign-in data (``initData``) that Telegram signs
  with the bot token. Only ``OWNER_ID`` is let in, and the data expires after an hour.
- Changes (move, Trash) are POST requests that must be JSON, so a browser page
  on another site cannot make them: a cross-site page cannot send the sign-in header.
- Every response carries a Content-Security-Policy that blocks inline script
  and styles, and nothing is sent back with CORS, so other sites can't read it.
- Requests are size-limited, file IDs are checked against the database, and a
  change may touch at most MAX_BATCH files.
- Deleting moves files to Trash; only files already in Trash can be deleted for good.

Files are opened the same way as share links: the page asks the bot for a
short-lived link, and the bot sends the file when it is opened.
"""

from __future__ import annotations

from collections import Counter

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote

import mimetypes
import re
import secrets
import shutil
from collections import deque

from aiohttp import web
from telegram import MenuButtonDefault, MenuButtonWebApp, WebAppInfo
from telegram.error import RetryAfter, TelegramError

import mtproto
import services
from dbthread import db as _db
from archive import backup_ages, backup_health, send_backup
from cards import _cell_bytes, make_preview, needs_preview
from config import ARCHIVE_CHAT_ID, BOT_TOKEN, DATA_DIR, IST, OWNER_ID
from media import classify_by_extension, effective_type
from paths import child_path, normalize_path, parent_path
from timeline import bounds_for
from store import Store, now_ist_iso
from uploads import _media_of

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
STATIC = {
    "/": ("miniapp_page.html", "text/html; charset=utf-8"),
    "/app.js": ("miniapp_app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("miniapp_style.css", "text/css; charset=utf-8"),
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
SEARCH_LIMIT = 200
MAX_QUERY = 200
MAX_BATCH = 200
MAX_BODY = 64 * 1024  # bytes
MAX_UPLOAD = 50 * 1000 * 1000  # the Bot API's limit for files a bot sends
UPLOAD_FORM_ALLOWANCE = 1_000_000  # room for multipart headers around the file
SHARE_HOURS = (1, 24, 168)
SORTS = ("newest", "oldest", "alpha", "size", "smallest", "type", "modified")
FILTERS = ("all", "photo", "video", "document", "audio", "other")
# Folder colours and icons offered when a folder is created; anything else is refused.
FOLDER_COLORS = ("red", "purple", "blue", "yellow", "orange", "green")
FOLDER_ICONS = ("folder", "star", "photo", "audio", "document", "video")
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
    for name in store.list_subfolders(path):
        child = normalize_path(f"{path}/{name}")
        count, size = totals.get(child, (0, 0))
        style = styles.get(child, {})
        folders.append({"name": name, "path": child, "count": count, "size": size,
                        "color": style.get("color", ""), "icon": style.get("icon", "folder")})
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


def build_web_app(bot, store: Store, username: str,
                  bot_token: str = BOT_TOKEN, owner_id: int = OWNER_ID,
                  read_per_minute: int = READ_PER_MINUTE,
                  write_per_minute: int = WRITE_PER_MINUTE) -> web.Application:
    reads = RateLimiter(read_per_minute)
    writes = RateLimiter(write_per_minute)

    def expected_type(path: str) -> str:
        if path == "/api/upload":
            return "multipart/form-data"
        return "application/octet-stream" if is_chunk(path) else "application/json"

    def is_chunk(path: str) -> bool:
        return path.startswith("/api/upload/") and path.endswith("/chunk")

    @web.middleware
    async def guard(request, handler):
        response = None
        # Play links carry their own short-lived token and are not counted: seeking sends many requests.
        if request.path.startswith("/api/"):
            if not verify_init_data(request.headers.get("X-Init-Data", ""), bot_token, owner_id):
                response = _bad("Not allowed. Reopen the drive from your bot.", 401)
            elif request.method == "POST" and request.content_type != expected_type(request.path):
                response = _bad("Send JSON.", 415)
            # Chunks are capped by size and by the session's declared length, so they do not use the write budget.
            elif request.method == "POST" and not is_chunk(request.path) and not writes.allow():
                response = _bad("Too many changes. Wait a minute and try again.", 429)
            elif request.method != "POST" and not reads.allow():
                response = _bad("Too many requests. Wait a minute and try again.", 429)
        if response is None:
            response = await handler(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    async def static(request):
        name, ctype = STATIC[request.path]
        return web.Response(body=(HERE / name).read_bytes(), content_type=ctype.split(";")[0],
                            charset="utf-8")

    async def folder(request):
        path = _safe_path(request.query.get("path", "Root"))
        if path is None:
            return _bad("Bad folder.")
        sort = request.query.get("sort", "newest")
        if sort not in SORTS:
            sort = "newest"
        offset, limit, chosen = _page_args(request.query)
        # Database work runs in a thread so a large folder does not stall the event loop.
        payload = await asyncio.to_thread(
            _folder_payload, store, path, sort, chosen, offset, limit)
        return web.json_response(payload)

    async def folders(_request):
        return web.json_response({"folders": sorted(await _db(store.all_folder_paths))})

    async def search(request):
        args = request.query
        q = args.get("q", "").strip()[:MAX_QUERY]
        offset, limit, chosen = _page_args(args)
        scope = _safe_path(args.get("folder")) if args.get("folder") else None
        if args.get("folder") and scope is None:
            return _bad("That folder does not exist.", 404)

        def number(key):
            try:
                return max(0, min(int(args.get(key, "0")), 10**12))
            except ValueError:
                return 0

        days, low, high = min(number("days"), 36500), number("min"), number("max")
        fav, shared = args.get("fav") == "1", args.get("shared") == "1"
        dup = args.get("dup") == "1"
        if not (q or fav or shared or dup or days or low or high):
            return web.json_response({"files": [], "folders": [], "total": 0, "has_more": False})
        since = (datetime.now(IST) - timedelta(days=days)).isoformat() if days else None
        now = now_ist_iso()
        records = await _db(store.search, q, folder=scope, since=since)
        if dup:  # same Telegram content stored more than once, anywhere in the drive
            seen = Counter(r.get("file_unique_id") for r in await _db(store.all_files))
            records = [r for r in records if r.get("file_unique_id") and seen[r["file_unique_id"]] > 1]
        if fav:
            records = [r for r in records if r.get("favourite")]
        if shared:
            records = [r for r in records if r.get("share_token")
                       and (not r.get("share_expires_at") or r["share_expires_at"] > now)]
        if low or high:  # a file of unknown size cannot match a size filter
            records = [r for r in records if r.get("file_size") is not None
                       and r["file_size"] >= low and (not high or r["file_size"] <= high)]
        # filter first, then cap, so filtered results are not lost beyond the cap
        matching = [f for f in map(_file_json, records) if _matches_filter(f["type"], chosen)][:SEARCH_LIMIT]
        folders = []
        if q and not offset and chosen == "all" and not (fav or shared or dup or days or low or high):
            for p in sorted(await _db(store.all_folder_paths)):
                name = p.rsplit("/", 1)[-1]
                if p != "Root" and q.lower() in name.lower() and (not scope or p.startswith(scope + "/")):
                    folders.append({"name": name, "path": p, "count": await _db(store.tree_file_count, p)})
        sort = request.query.get("sort")
        if sort == "alpha":
            matching.sort(key=lambda f: f["name"].lower())
        elif sort == "size":
            matching.sort(key=lambda f: f["size"] or 0, reverse=True)
        elif sort == "smallest":
            matching = _smallest_first(matching)
        elif sort == "type":
            matching = _by_type(matching)
        elif sort == "modified":
            matching = _last_changed(matching)
        elif sort == "oldest":
            matching.sort(key=lambda f: str(f.get("stored_at")))
        page = matching[offset:offset + limit]
        return web.json_response({"files": page, "folders": folders[:20], "total": len(matching),
                                  "has_more": offset + limit < len(matching), "offset": offset})

    async def thumb(request):
        rec = await _db(store.get_file, int(request.match_info["id"]))
        if rec is None or rec.get("deleted_at"):
            return web.Response(status=404)
        data = await _cell_bytes(bot, rec)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=3600"})

    async def open_link(request):
        mid = int(request.match_info["id"])
        rec = await _db(store.get_file, mid)
        if rec is None or rec.get("deleted_at"):
            return _bad("That file no longer exists.", 404)
        token = await _db(store.get_or_create_share_token, mid, LINK_HOURS)
        return web.json_response({"url": f"https://t.me/{username}?start=f_{token}"})

    async def _batch(request, trashed: bool = False) -> tuple[list[int], dict] | web.Response:
        """Read and check the file IDs of a change. Returns (ids, body) or an error response.

        With ``trashed`` the files must be in Trash; otherwise they must be live.
        """
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return _bad("Bad request.")
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not ids or len(ids) > MAX_BATCH:
            return _bad(f"Choose between 1 and {MAX_BATCH} files.")
        if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            return _bad("Bad file IDs.")
        unique = list(dict.fromkeys(ids))
        for mid in unique:
            rec = await _db(store.get_file, mid)
            if rec is None or bool(rec.get("deleted_at")) != trashed:
                return _bad("Some files changed. Reopen the drive and try again.", 409)
        return unique, body

    async def _json(request) -> dict | None:
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return None
        return body if isinstance(body, dict) else None

    async def _live_file(mid: int) -> dict | None:
        rec = await _db(store.get_file, mid)
        return rec if rec is not None and not rec.get("deleted_at") else None

    async def file_details(request):
        if (seen := await _live_file(int(request.match_info["id"]))):
            await _db(store.record_open, seen["message_id"])
        rec = await _live_file(int(request.match_info["id"]))
        if rec is None:
            return _bad("That file no longer exists.", 404)
        info = _file_json(rec)
        info.update({
            "folder": rec["folder"], "note": rec.get("note") or "",
            "duration": rec.get("duration"), "size_known": rec.get("file_size") is not None,
        })
        return web.json_response(info)

    async def rename_file(request):
        body = await _json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await _live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        rec = await _live_file(mid)
        name = _clean_name(body.get("name"))
        if name is None:
            return _bad("Enter a name without slashes, up to 200 characters.")
        suffix = Path(rec["filename"]).suffix
        if suffix and classify_by_extension(name) == "other" and not name.lower().endswith(suffix.lower()):
            name = _clean_name(name + suffix) or name
        await _db(store.update_file, mid, filename=name)
        return web.json_response({"name": name})

    async def set_tags(request):
        body = await _json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await _live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        tags = _clean_tags(body.get("tags"))
        if tags is None:
            return _bad("Use up to 20 tags, each up to 30 characters, without commas.")
        await _db(store.set_tags, mid, tags)
        return web.json_response({"tags": tags})

    async def set_favourite(request):
        body = await _json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await _live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        on = bool(body.get("on"))
        await _db(store.update_file, mid, favourite=on)
        return web.json_response({"favourite": on})

    async def set_note(request):
        body = await _json(request)
        mid = body.get("id") if body else None
        if not isinstance(mid, int) or isinstance(mid, bool) or await _live_file(mid) is None:
            return _bad("That file no longer exists.", 404)
        note = body.get("note", "")
        if not isinstance(note, str) or len(note) > 500:
            return _bad("Notes can be up to 500 characters.")
        await _db(store.update_file, mid, note=note.strip() or None)
        return web.json_response({"note": note.strip()})

    async def create_folder(request):
        body = await _json(request)
        parent = _safe_path(body.get("parent") if body else None)
        name = _clean_name(body.get("name") if body else None)
        if parent is None or not await _db(store.folder_exists, parent):
            return _bad("That folder does not exist.", 404)
        if name is None:
            return _bad("Enter a folder name without slashes, up to 200 characters.")
        path = child_path(parent, name)
        if await _db(store.folder_exists, path):
            return _bad("A folder with that name already exists.", 409)
        await _db(store.create_folder, path)
        color = body.get("color") if body else None
        icon_name = body.get("icon") if body else None
        if color in FOLDER_COLORS and icon_name in FOLDER_ICONS:
            await _db(store.set_folder_style, path, color, icon_name)
        return web.json_response({"path": path})

    async def rename_folder(request):
        body = await _json(request)
        path = _safe_path(body.get("path") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be renamed.", 404)
        name = _clean_name(body.get("name"))
        if name is None:
            return _bad("Enter a folder name without slashes, up to 200 characters.")
        try:
            await _db(store.rename_folder, path, child_path(parent_path(path), name))
        except ValueError as exc:
            return _bad(str(exc), 409)
        return web.json_response({"path": child_path(parent_path(path), name)})

    async def move_folder(request):
        body = await _json(request)
        path = _safe_path(body.get("path") if body else None)
        dest = _safe_path(body.get("dest") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be moved.", 404)
        if dest is None or (dest != "Root" and not await _db(store.folder_exists, dest)):
            return _bad("That destination no longer exists.", 404)
        new_path = child_path(dest, path.rsplit("/", 1)[-1])
        if new_path == path:
            return _bad("The folder is already there.", 409)
        try:
            await _db(store.rename_folder, path, new_path)
        except ValueError as exc:
            return _bad(str(exc), 409)
        return web.json_response({"path": new_path})

    copy_lock = asyncio.Lock()

    async def _copy_message(mid):
        for attempt in (1, 2):
            try:
                return await bot.copy_message(
                    chat_id=ARCHIVE_CHAT_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except RetryAfter as exc:
                retry = exc.retry_after
                wait = retry.total_seconds() if hasattr(retry, "total_seconds") else retry
                if attempt == 2 or wait > 60:
                    raise
                await asyncio.sleep(wait)

    async def copy_folder(request):
        body = await _json(request)
        path = _safe_path(body.get("path") if body else None)
        dest = _safe_path(body.get("dest") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be copied.", 404)
        if dest is None or (dest != "Root" and not await _db(store.folder_exists, dest)):
            return _bad("That destination no longer exists.", 404)
        if dest == path or dest.startswith(path + "/"):
            return _bad("A folder cannot be copied into itself.", 409)
        if copy_lock.locked():
            return _bad("Another folder copy is still running.", 409)
        async with copy_lock:
            new_path = child_path(dest, path.rsplit("/", 1)[-1])
            if await _db(store.folder_exists, new_path):
                return _bad("A folder with that name is already there.", 409)
            inside = lambda p: p == path or p.startswith(path + "/")
            files = [r for r in await _db(store.all_files) if inside(r["folder"])]
            if len(files) > 50:
                return _bad("Folder copy is limited to 50 files. Copy a smaller subfolder.", 413)
            for folder in sorted(p for p in await _db(store.all_folder_paths) if inside(p)):
                await _db(store.ensure_folder, new_path + folder[len(path):])
            for done, rec in enumerate(files):
                try:
                    sent = await _copy_message(rec["message_id"])
                except TelegramError:
                    return _bad(f"Telegram stopped after {done} of {len(files)} files. "
                                "Trash the partial copy before retrying.", 502)
                await _db(store.add_file, {
                    **rec, "message_id": sent.message_id,
                    "folder": new_path + rec["folder"][len(path):], "stored_at": now_ist_iso(),
                    "favourite": False, "share_token": None, "share_expires_at": None, "share_once": 0})
        return web.json_response({"path": new_path, "copied": len(files)})

    async def trash_folder(request):
        body = await _json(request)
        path = _safe_path(body.get("path") if body else None)
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be moved to Trash.", 404)
        return web.json_response({"trashed": len(await _db(services.trash_folder, store, path))})

    async def _fetch_to_cache(rec: dict, path: Path) -> bool:
        """Download a small video from the Bot API into the cache. False if that fails."""
        part = path.with_suffix(".part")
        try:
            tg_file = await bot.get_file(rec["send_file_id"])
            data = bytes(await tg_file.download_as_bytearray())
            VIDEO_CACHE.mkdir(parents=True, exist_ok=True)
            part.write_bytes(data)
        except Exception:
            part.unlink(missing_ok=True)
            log.warning("could not download video %s", rec["message_id"], exc_info=True)
            return False
        part.replace(path)
        _trim_cache()
        return True

    async def _fetch_via_mtproto(rec: dict, path: Path) -> bool:
        """Fetch a larger video through MTProto into the cache. False if that fails."""
        part = path.with_suffix(".part")
        try:
            VIDEO_CACHE.mkdir(parents=True, exist_ok=True)
            ok = await mtproto.download(rec["message_id"], part, whole=True)
        except Exception:
            ok = False
        if not ok:
            part.unlink(missing_ok=True)
            return False
        part.replace(path)
        _trim_cache()
        return True

    async def _download(file_id: str) -> bytes:
        tg_file = await bot.get_file(file_id)
        return bytes(await tg_file.download_as_bytearray())

    async def preview(request):
        rec = await _live_file(int(request.match_info["id"]))
        if rec is None or rec.get("send_kind") not in ("photo", "document"):
            return _bad("No preview for this file.", 404)
        mime = "image/jpeg" if rec["send_kind"] == "photo" else mimetypes.guess_type(rec["filename"])[0]
        if not mime or not mime.startswith("image/"):
            return _bad("No preview for this file.", 415)
        if not rec.get("send_file_id") or (rec.get("file_size") or 0) > BOT_DOWNLOAD_LIMIT:
            return _bad("Too large to preview here. Open it in the chat.", 413)
        try:
            data = await _download(rec["send_file_id"])
        except Exception:
            return _bad("Could not load the preview. Try again.", 502)
        return web.Response(body=data, content_type=mime, headers={"Cache-Control": "private, max-age=600"})

    async def stream_token(request):
        body = await _json(request)
        mid = body.get("id") if body else None
        rec = await _live_file(mid) if isinstance(mid, int) and not isinstance(mid, bool) else None
        if rec is None or (not body.get("download") and not (_matches_filter(rec.get("type"), "video") or _matches_filter(rec.get("type"), "audio"))):
            return _bad("That video no longer exists.", 404)
        # The token travels in an HttpOnly cookie scoped to this file, not in the URL,
        # so it stays out of logs, referrers and history.
        token = make_stream_token(mid, bot_token)
        reply = web.json_response({"url": f"/stream/{mid}" + ("?dl=1" if body.get("download") else "")})
        reply.set_cookie(stream_cookie(mid), token, max_age=STREAM_TTL, path=f"/stream/{mid}",
                         secure=True, httponly=True, samesite="Strict")
        return reply

    async def stream(request):
        mid = int(request.match_info["id"])
        if not check_stream_token(mid, request.cookies.get(stream_cookie(mid), ""), bot_token):
            return _bad("This play link has expired. Tap Play again.", 403)
        rec = await _live_file(mid)
        download = request.query.get("dl") == "1"
        if rec is None or (not download and not (_matches_filter(rec.get("type"), "video") or _matches_filter(rec.get("type"), "audio"))):
            return _bad("That video no longer exists.", 404)
        size = rec.get("file_size")
        if not size:
            return _bad("This video cannot be played here.", 404)
        headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
        path = _cache_file(mid)
        headers["Content-Type"] = mimetypes.guess_type(rec["filename"])[0] or "application/octet-stream"
        if download:
            # Only PDFs open in place. Anything else (HTML, SVG) must never render on this origin.
            how = "inline" if headers["Content-Type"] == "application/pdf" else "attachment"
            headers["Content-Disposition"] = f"{how}; filename*=UTF-8''{quote(rec['filename'])}"
        if not path.exists():
            if size <= BOT_DOWNLOAD_LIMIT and rec.get("send_file_id"):
                ok = await _fetch_to_cache(rec, path)
            elif size <= PLAY_LIMIT and mtproto.enabled():
                ok = await _fetch_via_mtproto(rec, path)
            else:
                return _bad("This video is too large to play here. Open it in the chat.", 413)
            if not ok:
                return _bad("Could not load the video. Try again.", 502)
        # FileResponse serves byte ranges, so seeking reads from the cached copy only.
        return web.FileResponse(path, headers=headers)


    async def timeline(_request):
        now = datetime.now(IST)
        quick = []
        for key in ("t", "w"):
            title, start, end = bounds_for(key, now)
            quick.append({"key": key, "label": title, "count": len(await _db(store.stored_between, start, end))})
        months = [{"key": f"m:{month}", "label": datetime.strptime(month, "%Y-%m").strftime("%B %Y"),
                   "count": count} for month, count in (await _db(store.stored_months))[:24]]
        return web.json_response({"quick": quick, "months": months})

    async def timeline_files(request):
        bounds = bounds_for(request.query.get("key", ""), datetime.now(IST))
        if bounds is None:
            return _bad("Unknown period.", 404)
        title, start, end = bounds
        offset, limit, chosen = _page_args(request.query)
        matching = [_file_json(r) for r in await _db(store.stored_between, start, end)]
        matching = [f for f in matching if _matches_filter(f["type"], chosen)]
        if request.query.get("sort") == "smallest":
            matching = _smallest_first(matching)
        elif request.query.get("sort") == "modified":
            matching = _last_changed(matching)
        elif request.query.get("sort") == "type":
            matching = _by_type(matching)
        page = matching[offset:offset + limit]
        return web.json_response({"title": title, "files": page, "total": len(matching),
                                  "has_more": offset + limit < len(matching), "offset": offset})

    async def storage(request):
        path = _safe_path(request.query.get("path", "Root"))
        if path is None:
            return _bad("Bad folder.")
        folders = []
        for name in await _db(store.list_subfolders, path):
            child = normalize_path(f"{path}/{name}")
            folders.append({"name": name, "path": child, "size": await _db(store.tree_size, child),
                            "count": await _db(store.tree_file_count, child)})
        folders.sort(key=lambda f: f["size"], reverse=True)
        types = sorted((await _db(store.type_sizes, path)).items(), key=lambda kv: kv[1], reverse=True)
        return web.json_response({
            "path": path, "size": await _db(store.tree_size, path), "count": await _db(store.tree_file_count, path),
            "types": [{"type": t, "size": size} for t, size in types], "folders": folders,
        })

    async def trash_list(_request):
        items = [{
            "id": r["message_id"], "name": r["filename"],
            "folder": r.get("trash_origin") or r["folder"],
            "deleted_at": r.get("deleted_at"), "size": r.get("file_size"),
        } for r in (await _db(store.list_trash))[:500]]
        return web.json_response({"files": items})

    async def restore(request):
        checked = await _batch(request, trashed=True)
        if isinstance(checked, web.Response):
            return checked
        ids, _body = checked
        restored = 0
        for mid in ids:
            if await _db(services.restore_one, store, mid):
                restored += 1
        return web.json_response({"restored": restored})

    async def shares(_request):
        def link(start):  # the owner can copy a link again; other screens never see the token
            return f"https://t.me/{username}?start={start}"

        files = [{"id": r["message_id"], "name": r["filename"], "expires_at": r.get("share_expires_at"),
                  "once": bool(r.get("share_once")), "url": link("f_" + r["share_token"])}
                 for r in await _db(store.active_file_shares)]
        folders = [{"path": r["path"], "expires_at": r["expires_at"], "once": bool(r["once"]),
                    "url": link("d_" + r["token"])} for r in await _db(store.active_folder_shares)]
        return web.json_response({"files": files, "folders": folders})

    async def revoke_share(request):
        body = await _json(request)
        kind = body.get("kind") if body else None
        if kind == "file":
            mid = body.get("id")
            if not isinstance(mid, int) or isinstance(mid, bool) or await _live_file(mid) is None:
                return _bad("That link no longer exists.", 404)
            await _db(services.revoke_file_share, store, mid)
        elif kind == "folder":
            path = _safe_path(body.get("path"))
            if path is None:
                return _bad("That link no longer exists.", 404)
            await _db(services.revoke_folder_share, store, path)
        else:
            return _bad("Unknown link type.")
        return web.json_response({"revoked": True})

    async def move(request):
        checked = await _batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, body = checked
        dest = _safe_path(body.get("dest"))
        if dest is None or not await _db(store.folder_exists, dest):
            return _bad("That folder does not exist.", 404)
        return web.json_response({"moved": await _db(store.move_files, ids, dest)})

    async def trash(request):
        checked = await _batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, _body = checked
        trashed = await _db(services.trash_files, store, ids)
        return web.json_response({"trashed": len(trashed)})

    async def _store_upload(data: bytes, name: str, folder: str, force: bool) -> web.Response:
        """Send one file to the archive group and record it. Used by every upload route."""
        try:
            msg = await bot.send_document(
                chat_id=ARCHIVE_CHAT_ID, document=data, filename=name,
                disable_content_type_detection=True)
        except RetryAfter:
            await _db(store.log_upload, name, folder, len(data), "failed", "Telegram is busy.")
            return _bad("Telegram is busy. Wait a minute and retry.", 429)
        except TelegramError:
            log.warning("upload failed", exc_info=True)
            await _db(store.log_upload, name, folder, len(data), "failed", "Telegram did not accept the file.")
            return _bad("Telegram did not accept the file. Retry.", 502)
        try:
            kind, obj = _media_of(msg)
            dups = await _db(store.find_duplicates, obj.file_unique_id)
            if dups and not force:
                await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=msg.message_id)
                note = f"Already stored as {dups[0]['filename']} in {dups[0]['folder']}."
                await _db(store.log_upload, name, folder, len(data), "duplicate", note)
                return _bad(note, 409)
            thumb_obj = getattr(obj, "thumbnail", None)
            file_type = classify_by_extension(name)
            rec = {
                "message_id": msg.message_id, "filename": name, "folder": folder,
                "type": file_type, "stored_at": now_ist_iso(), "file_size": len(data),
                "duration": getattr(obj, "duration", None),
                "thumb_file_id": thumb_obj.file_id if thumb_obj else None,
                "file_unique_id": obj.file_unique_id,
                "send_file_id": obj.file_id, "send_kind": kind,
            }
            await _db(store.add_file, rec)
        except Exception:
            log.exception("could not record an upload")
            await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=msg.message_id)
            await _db(store.log_upload, name, folder, len(data), "failed", "Could not save the file.")
            return _bad("Could not save the file. Retry.", 500)
        await _db(store.log_upload, name, folder, len(data), "stored", None, msg.message_id)
        if needs_preview(rec):
            try:
                await make_preview(bot, rec, obj.file_id)
            except Exception:
                log.warning("no preview for %s", msg.message_id)
        return web.json_response({"file": _file_json(rec)})

    async def upload(request):
        """One-shot multipart upload, kept for older pages. The current page uses the resumable routes."""
        folder = _safe_path(request.query.get("folder", "Root"))
        if folder is None or not await _db(store.folder_exists, folder):
            return _bad("That folder does not exist.", 404)
        # Refuse oversized requests from the header, before any of the body is read into memory.
        if request.content_length and request.content_length > MAX_UPLOAD + UPLOAD_FORM_ALLOWANCE:
            return _bad("Files over 50 MB must be sent in the chat.", 413)
        part = await (await request.multipart()).next()
        name = _clean_name(getattr(part, "filename", None))
        if name is None:
            return _bad("That file name cannot be used.")
        data = bytearray()
        while chunk := await part.read_chunk():
            data += chunk
            if len(data) > MAX_UPLOAD:
                return _bad("Files over 50 MB must be sent in the chat.", 413)
        if not data:
            return _bad("That file is empty.")
        return await _store_upload(bytes(data), name, folder, request.query.get("force") == "1")

    async def upload_start(request):
        """Open a resumable upload. The bytes follow in chunks, so the page can pause and resume."""
        try:
            body = await request.json()
        except ValueError:
            return _bad("Bad request.")
        if not isinstance(body, dict):
            return _bad("Bad request.")
        name = _clean_name(body.get("name"))
        folder = _safe_path(body.get("folder", "Root"))
        size = body.get("size")
        if name is None:
            return _bad("That file name cannot be used.")
        if folder is None or not await _db(store.folder_exists, folder):
            return _bad("That folder does not exist.", 404)
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            return _bad("Bad request.")
        if size == 0:
            return _bad("That file is empty.")
        if size > MAX_UPLOAD:
            return _bad("Files over 50 MB must be sent in the chat.", 413)
        sid = secrets.token_hex(12)
        await _db(_new_session, sid, {"name": name, "folder": folder, "size": size, "created": time.time()})
        return web.json_response({"id": sid, "received": 0, "size": size})

    async def upload_status(request):
        found = await _db(_load_session, request.match_info["id"])
        if found is None:
            return _bad("That upload has ended.", 404)
        _dir, meta = found
        received = await _db(_received_bytes, request.match_info["id"])
        return web.json_response({"received": received, "size": meta["size"], "name": meta["name"]})

    async def upload_chunk(request):
        sid = request.match_info["id"]
        try:
            offset = int(request.query.get("offset", ""))
        except ValueError:
            return _bad("Bad request.")
        if await _db(_load_session, sid) is None:
            return _bad("That upload has ended.", 404)
        body = await _read_capped(request.content, UPLOAD_CHUNK_MAX)
        if body is None:
            return _bad("Chunks are at most 4 MB.", 413)
        state, value = await _db(_append_chunk, sid, offset, body)
        if state == "gone":
            return _bad("That upload has ended.", 404)
        if state == "conflict":
            return web.json_response(
                {"error": "The upload moved on. Resume from the received position.", "received": value}, status=409)
        if state == "too big":
            return _bad("That is more than the file was declared to be.", 400)
        return web.json_response({"received": value})

    async def upload_finish(request):
        sid = request.match_info["id"]
        found = await _db(_load_session, sid)
        if found is None:
            return _bad("That upload has ended.", 404)
        session_dir, meta = found
        received = await _db(_received_bytes, sid)
        if received != meta["size"]:
            return web.json_response(
                {"error": "The upload is not complete yet.", "received": received}, status=409)
        if not await _db(store.folder_exists, meta["folder"]):
            return _bad("That folder does not exist.", 404)
        data = await _db((session_dir / "data.bin").read_bytes)
        # The session is kept unless the file is stored, so a duplicate can be retried with force.
        response = await _store_upload(data, meta["name"], meta["folder"], request.query.get("force") == "1")
        if response.status == 200:
            await _db(shutil.rmtree, session_dir, True)
        return response

    async def upload_cancel(request):
        session_dir = _session_dir(request.match_info["id"])
        if session_dir is not None:
            await _db(shutil.rmtree, session_dir, True)
        return web.json_response({"ok": True})

    async def upload_log_view(_request):
        return web.json_response({"uploads": await _db(store.upload_log, 100)})


    async def share(request):
        try:
            body = await request.json()
            hours, once = int(body["hours"]), body.get("once") is True
        except (ValueError, KeyError, TypeError):
            return _bad("Bad request.")
        if hours not in SHARE_HOURS:
            return _bad("Pick 1 hour, 1 day or 7 days.")
        try:
            if "path" in body:
                path = _safe_path(body["path"])
                if path is None:
                    return _bad("That folder cannot be shared.", 404)
                start = "d_" + await _db(services.share_folder, store, path, hours, once)
            else:
                start = "f_" + await _db(services.share_file, store, body.get("id"), hours, once)
        except services.ServiceError as err:
            return _bad(err.message, err.status)
        return web.json_response({"url": f"https://t.me/{username}?start={start}"})

    def listing(records):
        return [_file_json(r) for r in records]

    async def home(_request):
        count, size = await _db(store.totals)
        return web.json_response({
            "count": count, "size": size, "folder_count": len(await _db(store.all_folder_paths) - {"Root"}),
            "pins": await _db(store.pins), "folders": await _db(store.recent_folders, 6), "files": listing(await _db(store.recent, 9))})

    async def recent(_request):
        try:
            limit = min(max(int(_request.query.get("limit", 60)), 1), 600)
        except ValueError:
            limit = 60
        found = await _db(store.recent, limit + 1)
        return web.json_response({"files": listing(found[:limit]), "has_more": len(found) > limit})

    async def saved(_request):
        return web.json_response({"pins": await _db(store.pins), "files": listing(await _db(store.favourites))})

    async def duplicates(_request):
        return web.json_response({"groups": [
            [{**_file_json(r), "folder": r["folder"]} for r in g] for g in (await _db(store.duplicate_groups))[:50]]})

    async def pin(request):
        try:
            path = _safe_path((await request.json())["path"])
        except (ValueError, KeyError, TypeError):
            return _bad("Bad request.")
        if path is None or path == "Root" or not await _db(store.folder_exists, path):
            return _bad("That folder cannot be pinned.", 404)
        await _db(store.toggle_pin, path)
        return web.json_response({"pinned": path in await _db(store.pins)})

    async def bulk(request):
        checked = await _batch(request)
        if isinstance(checked, web.Response):
            return checked
        ids, body = checked
        action = body.get("action")
        if action == "favourite":
            for mid in ids:
                await _db(store.update_file, mid, favourite=1)
        elif action == "rename":
            base = _clean_name(body.get("name"), 180)
            if base is None:
                return _bad("That name cannot be used.")
            stem, dot, ext = base.rpartition(".")
            if not dot:
                stem, ext = base, ""
            for n, mid in enumerate(ids, 1):
                rec = await _db(store.get_file, mid)
                suffix = dot + ext
                if not dot:
                    own = rec["filename"].rpartition(".")
                    suffix = own[1] + own[2] if own[0] else ""
                name = f"{stem} {n}{suffix}" if len(ids) > 1 else stem + suffix
                if name != rec["filename"]:
                    await _db(store.update_file, mid, filename=await _db(store.unique_name, rec["folder"], rec["type"], name))
        elif action == "copy":
            dest = _safe_path(body.get("dest"))
            if dest is None or not await _db(store.folder_exists, dest):
                return _bad("That folder does not exist.", 404)
            for done, mid in enumerate(ids):
                rec = await _db(store.get_file, mid)
                try:
                    sent = await bot.copy_message(
                        chat_id=ARCHIVE_CHAT_ID, from_chat_id=ARCHIVE_CHAT_ID, message_id=mid)
                except TelegramError:
                    return _bad(f"Telegram stopped after {done} of {len(ids)} copies.", 502)
                await _db(store.add_file, {
                    **rec, "message_id": sent.message_id, "folder": dest, "stored_at": now_ist_iso(),
                    "favourite": False, "share_token": None, "share_expires_at": None, "share_once": 0})
        else:
            return _bad("Unknown action.")
        return web.json_response({"done": len(ids)})

    async def largest_folders(_request):
        sizes = [{"path": p, "size": await _db(store.tree_size, p)} for p in await _db(store.all_folder_paths) if p != "Root"]
        return web.json_response({"folders": sorted(sizes, key=lambda f: -f["size"])[:10]})

    async def set_type(request):
        try:
            body = await request.json()
            mid, kind = body["id"], body["type"]
        except (ValueError, KeyError, TypeError):
            return _bad("Bad request.")
        rec = await _db(store.get_file, mid) if type(mid) is int else None
        if rec is None or rec.get("deleted_at"):
            return _bad("That file no longer exists.", 404)
        if kind not in ("photo", "video", "document", "audio", "other"):
            return _bad("Unknown file type.")
        await _db(store.update_file, mid, type=kind)
        return web.json_response({"type": kind})

    async def size_history_api(request):
        try:
            days = int(request.query.get("days", "30"))
        except ValueError:
            return _bad("Bad period.")
        days = min(365, max(1, days))
        rows = await _db(store.size_history, days)
        return web.json_response({"days": [{"day": d, "bytes": b} for d, b in rows]})

    async def backup_now(_request):
        # The same snapshot the bot's /backup command sends, sent to the owner's chat.
        try:
            await send_backup(bot, store, "manual", "Manual backup from the mini app.")
        except Exception as e:  # noqa: BLE001 - report any failure to the page
            log.exception("manual backup failed")
            return _bad(f"Backup failed: {e}", 502)
        return web.json_response({"ok": True, "backups": [{"status": s, "age": a} for s, a in zip(backup_health(), backup_ages())]})

    async def activity(_request):
        return web.json_response({
            "opened": listing(await _db(store.recently_opened)), "ended": await _db(store.ended_shares), "expired": await _db(store.expired_shares),
            "backups": [{"status": s, "age": a} for s, a in zip(backup_health(), backup_ages())]})

    app = web.Application(middlewares=[guard], client_max_size=MAX_BODY)
    for route in STATIC:
        app.router.add_get(route, static)
    app.router.add_get("/api/folder", folder)
    app.router.add_get("/api/folders", folders)
    app.router.add_get("/api/search", search)
    app.router.add_get("/api/thumb/{id:\\d+}", thumb)
    app.router.add_get("/api/open/{id:\\d+}", open_link)
    app.router.add_post("/api/move", move)
    app.router.add_post("/api/trash", trash)
    app.router.add_get("/api/file/{id:\\d+}", file_details)
    app.router.add_post("/api/rename", rename_file)
    app.router.add_post("/api/tags", set_tags)
    app.router.add_post("/api/favourite", set_favourite)
    app.router.add_post("/api/note", set_note)
    app.router.add_post("/api/folder/create", create_folder)
    app.router.add_post("/api/folder/rename", rename_folder)
    app.router.add_post("/api/folder/trash", trash_folder)
    app.router.add_post("/api/folder/move", move_folder)
    app.router.add_post("/api/folder/copy", copy_folder)
    app.router.add_get("/api/trash", trash_list)
    app.router.add_get("/api/timeline", timeline)
    app.router.add_get("/api/timeline/files", timeline_files)
    app.router.add_get("/api/storage", storage)
    app.router.add_get("/api/preview/{id:\\d+}", preview)
    async def delete_forever(request):
        checked = await _batch(request, trashed=True)
        if isinstance(checked, web.Response):
            return checked
        ids, _body = checked
        left_in_archive = 0
        for mid in ids:
            await _db(store.hard_delete_file, mid)
            try:
                await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=mid)
            except Exception:
                log.warning("Could not delete archive message %s", mid, exc_info=True)
                left_in_archive += 1
        return web.json_response({"deleted": len(ids), "left_in_archive": left_in_archive})

    app.router.add_post("/api/trash/delete", delete_forever)
    app.router.add_post("/api/stream-token", stream_token)
    app.router.add_get("/stream/{id:\\d+}", stream)
    app.router.add_post("/api/restore", restore)
    app.router.add_get("/api/shares", shares)
    for route, handler in (("home", home), ("recent", recent), ("saved", saved), ("duplicates", duplicates)):
        app.router.add_get(f"/api/{route}", handler)
    app.router.add_post("/api/pin", pin)
    app.router.add_get("/api/activity", activity)
    app.router.add_get("/api/size-history", size_history_api)
    app.router.add_post("/api/backup", backup_now)
    app.router.add_post("/api/type", set_type)
    app.router.add_get("/api/largest-folders", largest_folders)
    app.router.add_post("/api/bulk", bulk)
    app.router.add_post("/api/upload", upload)
    app.router.add_post("/api/upload/start", upload_start)
    app.router.add_get("/api/upload/{id}", upload_status)
    app.router.add_delete("/api/upload/{id}", upload_cancel)
    app.router.add_post("/api/upload/{id}/chunk", upload_chunk)
    app.router.add_post("/api/upload/{id}/finish", upload_finish)
    app.router.add_get("/api/upload-log", upload_log_view)
    app.router.add_post("/api/share", share)
    app.router.add_post("/api/shares/revoke", revoke_share)
    return app


async def start(application) -> None:
    """Start the web server beside the bot. Does nothing unless Railway sets PORT."""
    port = int(os.environ.get("PORT", "0") or 0)
    if not port:
        log.info("Mini App is off: PORT is not set")
        return
    me = await application.bot.get_me()
    web_app = build_web_app(application.bot, application.bot_data["store"], me.username)
    runner = web.AppRunner(web_app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    application.bot_data["miniapp_runner"] = runner
    await set_menu_button(application.bot)
    log.info("Mini App listening on port %s", port)


async def set_menu_button(bot, owner_id: int = OWNER_ID) -> None:
    """Show the Drive button only in the owner's chat.

    The default button is reset first, so a button set by an earlier version
    of the bot stops showing for everyone else.
    """
    await bot.set_chat_menu_button(menu_button=MenuButtonDefault())
    public_url = os.environ.get("PUBLIC_URL", "").strip()
    if public_url:
        await bot.set_chat_menu_button(
            chat_id=owner_id,
            menu_button=MenuButtonWebApp(text="Drive", web_app=WebAppInfo(url=public_url)))


async def stop(application) -> None:
    runner = application.bot_data.pop("miniapp_runner", None)
    if runner is not None:
        await runner.cleanup()
