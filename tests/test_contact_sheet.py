"""Contact sheet layout: near 4:3 so Telegram does not crop it, with header and empty-state text."""

import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import media  # noqa: E402


def _size(data: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(data)).size


def test_full_page_stays_close_to_four_by_three():
    thumbs = [media.render_thumbnail(None, "video", 75, size=media.SHEET_CELL)] * 12
    w, h = _size(media.render_contact_sheet(thumbs, 3, header="Root/Work · 15 file(s)"))
    assert 1.1 <= w / h <= 1.5


def test_empty_page_draws_its_message_not_a_blank_image():
    blank = media.render_contact_sheet([], 3, header="Root/Projects", empty_text="")
    message = media.render_contact_sheet([], 3, header="Root/Projects",
                                         empty_text="No files here. Open a folder below (3).")
    assert blank != message  # the text changes the pixels, so an empty folder is not mistaken for a blank one


def test_bad_thumbnail_gets_a_placeholder():
    data = media.render_contact_sheet([b"not an image"], 3)
    assert _size(data)[0] > 0
