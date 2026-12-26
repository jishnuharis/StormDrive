import asyncio
import hashlib
import io

import pytest
from PIL import Image

from media import (
    THUMB_SIZE,
    classify_by_extension,
    effective_type,
    fetch_thumbnail_bytes,
    format_ago,
    format_bytes,
    format_duration,
    format_uptime,
    mime_to_type,
    render_thumbnail,
    thumb_cache_path,
)

JPEG_MAGIC = b"\xff\xd8\xff"


def _decode(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def _png_bytes(colour=(200, 40, 40), size=(640, 360)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, format="PNG")
    return buf.getvalue()


# --- classification -------------------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("clip.mp4", "video"),
    ("SONG.MP3", "audio"),
    ("scan.PDF", "document"),
    ("bundle.zip", "archive"),
    ("main.py", "code"),
    ("unknown.zzz", "other"),
    ("noextension", "other"),
])
def test_classify_by_extension(name, expected):
    assert classify_by_extension(name) == expected


def test_effective_type_refines_generic_document_by_extension():
    assert effective_type({"type": "document", "filename": "lecture.mkv"}) == "video"


def test_effective_type_keeps_specific_stored_type():
    assert effective_type({"type": "photo", "filename": "holiday.mp4"}) == "photo"


def test_effective_type_keeps_document_when_extension_unknown():
    assert effective_type({"type": "document", "filename": "x.zzz"}) == "document"


def test_effective_type_other_with_known_extension_stays_other_when_stored_not_document():
    assert effective_type({"type": "other", "filename": "a.mp3"}) == "other"


# --- MIME mapping ---------------------------------------------------------

@pytest.mark.parametrize("mime, expected", [
    ("video/mp4", "video"),
    ("video/mp4; codecs=avc1", "video"),
    ("text/plain", "document"),
    ("image/x-foo", "image"),
    ("audio/x-unknown", "audio"),
    ("font/woff3", "font"),
    ("application/unknown", None),
    ("", None),
    (None, None),
])
def test_mime_to_type(mime, expected):
    assert mime_to_type(mime) == expected


# --- formatting -----------------------------------------------------------

@pytest.mark.parametrize("seconds, expected", [
    (0, "0:00"),
    (59, "0:59"),
    (61, "1:01"),
    (3599, "59:59"),
    (3600, "1:00:00"),
    (3725, "1:02:05"),
])
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected


def test_format_duration_none():
    assert format_duration(None) is None


def test_format_bytes():
    assert format_bytes(None) == "unknown"
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(5 * 1024 ** 2) == "5.0 MB"
    assert format_bytes(3 * 1024 ** 3) == "3.00 GB"


def test_format_ago_and_uptime():
    assert format_ago(30) == "30s ago"
    assert format_ago(120) == "2m ago"
    assert format_ago(7200) == "2h ago"
    assert format_ago(2 * 86400) == "2d ago"
    assert format_uptime(65) == "1m"
    assert format_uptime(3700) == "1h 1m"
    assert format_uptime(90000) == "1d 1h 0m"


# --- thumbnails -----------------------------------------------------------

def test_render_thumbnail_none_input_returns_jpeg_placeholder():
    data = render_thumbnail(None, "video", None)
    assert data.startswith(JPEG_MAGIC)
    assert _decode(data).size == THUMB_SIZE


def test_render_thumbnail_from_png_input_is_jpeg_at_target_size():
    data = render_thumbnail(_png_bytes(), "image", None)
    img = _decode(data)
    assert data.startswith(JPEG_MAGIC)
    assert img.size == THUMB_SIZE


def test_render_thumbnail_garbage_input_does_not_raise():
    data = render_thumbnail(b"not an image at all", "document", None)
    assert data.startswith(JPEG_MAGIC)
    assert _decode(data).size == THUMB_SIZE


def test_render_thumbnail_empty_bytes_falls_back_to_placeholder():
    data = render_thumbnail(b"", "audio", None)
    assert data.startswith(JPEG_MAGIC)


def test_duration_badge_changes_bottom_right_corner():
    plain = _decode(render_thumbnail(None, "video", None))
    badged = _decode(render_thumbnail(None, "video", 125))
    w, h = plain.size
    corner = (w - 90, h - 36, w, h)
    plain_pixels = plain.crop(corner).tobytes()
    badged_pixels = badged.crop(corner).tobytes()
    assert plain_pixels != badged_pixels


def test_duration_badge_leaves_top_left_untouched():
    plain = _decode(render_thumbnail(None, "video", None))
    badged = _decode(render_thumbnail(None, "video", 125))
    corner = (0, 0, 60, 30)
    assert plain.crop(corner).tobytes() == badged.crop(corner).tobytes()


# --- cache path -----------------------------------------------------------

def test_thumb_cache_path_keeps_safe_characters(tmp_path):
    p = thumb_cache_path(tmp_path, "AB-c_9")
    assert p == tmp_path / "AB-c_9.jpg"


def test_thumb_cache_path_strips_unsafe_characters(tmp_path):
    p = thumb_cache_path(tmp_path, "../../etc/passwd")
    assert p.parent == tmp_path
    assert "/" not in p.name and ".." not in p.name
    assert p.name == "etcpasswd.jpg"


def test_thumb_cache_path_hashes_when_nothing_safe_remains(tmp_path):
    raw = "../../"
    p = thumb_cache_path(tmp_path, raw)
    assert p.name == hashlib.sha1(raw.encode()).hexdigest() + ".jpg"
    assert p.parent == tmp_path


# --- fetch ----------------------------------------------------------------

class _FakeTgFile:
    def __init__(self, data=None, error=None):
        self._data = data
        self._error = error

    async def download_as_bytearray(self):
        if self._error:
            raise self._error
        return bytearray(self._data)


class _FakeBot:
    def __init__(self, tg_file=None, error=None):
        self._tg_file = tg_file
        self._error = error

    async def get_file(self, file_id):
        if self._error:
            raise self._error
        return self._tg_file


def test_fetch_thumbnail_returns_bytes():
    bot = _FakeBot(_FakeTgFile(data=b"abc"))
    assert asyncio.run(fetch_thumbnail_bytes(bot, "fid")) == b"abc"


def test_fetch_thumbnail_none_when_too_large():
    bot = _FakeBot(_FakeTgFile(data=b"x" * 10))
    assert asyncio.run(fetch_thumbnail_bytes(bot, "fid", max_bytes=5)) is None


def test_fetch_thumbnail_none_on_telegram_error():
    bot = _FakeBot(error=RuntimeError("file too big"))
    assert asyncio.run(fetch_thumbnail_bytes(bot, "fid")) is None


def test_fetch_thumbnail_none_on_download_error():
    bot = _FakeBot(_FakeTgFile(error=RuntimeError("network")))
    assert asyncio.run(fetch_thumbnail_bytes(bot, "fid")) is None
