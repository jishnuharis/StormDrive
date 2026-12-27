"""Off-site copies of the daily snapshot.

Set BACKUP_UPLOAD_URL to a base URL that accepts an HTTP PUT per file (for example a
WebDAV folder, or a presigned-upload proxy for an object store). Each snapshot is
PUT to ``<BACKUP_UPLOAD_URL>/<snapshot name>``. Set BACKUP_UPLOAD_TOKEN to send it as a
bearer token. With no URL set, nothing is uploaded.
"""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import quote

import aiohttp

from config import BACKUP_UPLOAD_TOKEN, BACKUP_UPLOAD_URL

log = logging.getLogger("stormdrive.offsite")
UPLOAD_TIMEOUT = aiohttp.ClientTimeout(total=20 * 60)


def enabled() -> bool:
    return bool(BACKUP_UPLOAD_URL)


async def upload_snapshot(path: Path) -> bool:
    """PUT one snapshot off-site. Returns True on success. Never raises."""
    if not enabled():
        return False
    target = f"{BACKUP_UPLOAD_URL.rstrip('/')}/{quote(path.name)}"
    headers = {"Content-Type": "application/x-sqlite3"}
    if BACKUP_UPLOAD_TOKEN:
        headers["Authorization"] = f"Bearer {BACKUP_UPLOAD_TOKEN}"
    try:
        with path.open("rb") as fh:
            async with aiohttp.ClientSession(timeout=UPLOAD_TIMEOUT) as session:
                async with session.put(target, data=fh, headers=headers) as res:
                    if res.status >= 300:
                        log.warning("off-site copy of %s failed: HTTP %s", path.name, res.status)
                        return False
        return True
    except (aiohttp.ClientError, OSError):
        log.warning("off-site copy of %s failed", path.name, exc_info=True)
        return False
