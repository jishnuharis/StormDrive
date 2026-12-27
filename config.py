"""Environment configuration and constants."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))

PAGE_SIZE = 12
RECENT_N = 12
TRASH_DAYS = 30
BACKUP_KEEP = 14
# Optional off-site copy of each daily snapshot: an HTTP PUT target and an optional bearer token.
BACKUP_UPLOAD_URL = os.environ.get("BACKUP_UPLOAD_URL", "").strip()
BACKUP_UPLOAD_TOKEN = os.environ.get("BACKUP_UPLOAD_TOKEN", "").strip()
# S3 or S3-compatible storage (AWS, Backblaze B2, Cloudflare R2, MinIO). Used instead of the PUT target when a bucket is set.
BACKUP_S3_ENDPOINT = os.environ.get("BACKUP_S3_ENDPOINT", "https://s3.amazonaws.com").strip().rstrip("/")
BACKUP_S3_BUCKET = os.environ.get("BACKUP_S3_BUCKET", "").strip()
BACKUP_S3_REGION = os.environ.get("BACKUP_S3_REGION", "us-east-1").strip()
BACKUP_S3_PREFIX = os.environ.get("BACKUP_S3_PREFIX", "").strip().strip("/")
BACKUP_S3_KEY_ID = os.environ.get("BACKUP_S3_KEY_ID", "").strip()
BACKUP_S3_SECRET = os.environ.get("BACKUP_S3_SECRET", "").strip()
DUPLICATE_WARN = True

# Telegram callback_data must stay within 64 bytes.
CALLBACK_MAX_BYTES = 64


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Missing required environment variable: {name}")
    return value


BOT_TOKEN = _required("BOT_TOKEN")
ARCHIVE_CHAT_ID = int(_required("ARCHIVE_CHAT_ID"))
OWNER_ID = int(_required("OWNER_ID"))
# Optional, from my.telegram.org: previews for videos over 20 MB.
API_ID = int(os.environ.get("API_ID", "").strip() or 0)
API_HASH = os.environ.get("API_HASH", "").strip()


def _resolve_db_path() -> tuple[Path, Path | None]:
    """Return (sqlite_path, legacy_json_path).

    A DB_PATH ending in .json is the old format. It is migrated into a sibling
    .sqlite file, and the .json file itself is left untouched.
    """
    raw = Path(os.environ.get("DB_PATH", "stormdrive.sqlite"))
    if raw.suffix.lower() == ".json":
        return raw.with_suffix(".sqlite"), raw
    return raw, None


DB_FILE, LEGACY_JSON = _resolve_db_path()
DATA_DIR = DB_FILE.parent
BACKUP_DIR = DATA_DIR / "backups"
THUMB_DIR = DATA_DIR / "thumbs"

for _d in (DATA_DIR, BACKUP_DIR, THUMB_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def now_label() -> str:
    return datetime.now(IST).strftime("%d %b %Y, %I:%M %p") + " IST"
