import re

import pytest

from paths import (
    IST,
    child_path,
    format_breadcrumb,
    is_within,
    normalize_path,
    now_ist_iso,
    parent_path,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, "Root"),
        ("", "Root"),
        ("/", "Root"),
        ("   ", "Root"),
        ("Root", "Root"),
        ("Root/", "Root"),
        ("/Root/", "Root"),
        ("  Root/A/ ", "Root/A"),
        ("A/B", "Root/A/B"),
        ("Root/A//B", "Root/A/B"),
        ("/A/B/", "Root/A/B"),
    ],
)
def test_normalize_path(raw, expected):
    assert normalize_path(raw) == expected


def test_parent_path():
    assert parent_path("Root/A/B") == "Root/A"
    assert parent_path("Root/A") == "Root"
    assert parent_path("Root") == "Root"
    assert parent_path(None) == "Root"


def test_child_path():
    assert child_path("Root", "A") == "Root/A"
    assert child_path("Root/A", "B") == "Root/A/B"
    assert child_path(None, "A") == "Root/A"


def test_format_breadcrumb():
    assert format_breadcrumb("Root/Work/2024") == "Root › Work › 2024"
    assert format_breadcrumb("Root") == "Root"


def test_is_within_respects_segment_boundary():
    assert is_within("Root/Work", "Root/Work")
    assert is_within("Root/Work/x", "Root/Work")
    assert not is_within("Root/Workshop", "Root/Work")
    assert is_within("Root/A", "Root")
    assert is_within("Root", "Root")


def test_now_ist_iso_has_ist_offset():
    value = now_ist_iso()
    assert value.endswith("+05:30")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+05:30", value)
    assert IST.utcoffset(None).total_seconds() == 5.5 * 3600
