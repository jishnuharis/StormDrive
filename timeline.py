"""Timeline view: files grouped by the day, week or month they were stored.

Keys used in callback data: ``t`` (today), ``w`` (this week, from Monday),
and ``m:YYYY-MM`` (one calendar month). Bounds are IST timestamps without an
offset, which compare correctly against the stored ``stored_at`` text.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from paths import IST


def _fmt(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def bounds_for(key: str, now: datetime) -> tuple[str, str, str] | None:
    """Return ``(title, start, end)`` for a timeline key, or None if it is not one."""
    today = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    if key == "t":
        return "Today", _fmt(today), _fmt(today + timedelta(days=1))
    if key == "w":
        monday = today - timedelta(days=today.weekday())
        return "This week", _fmt(monday), _fmt(monday + timedelta(days=7))
    if key.startswith("m:"):
        try:
            year, month = (int(part) for part in key[2:].split("-"))
            start = datetime(year, month, 1)
        except (ValueError, TypeError):
            return None
        end = datetime(year + (month == 12), month % 12 + 1, 1)
        return start.strftime("%B %Y"), _fmt(start), _fmt(end)
    return None
