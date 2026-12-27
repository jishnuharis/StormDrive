"""Off-site copies of the daily snapshot.

Two targets, chosen by configuration:

* S3 or S3-compatible storage (AWS, Backblaze B2, Cloudflare R2, MinIO): set
  BACKUP_S3_BUCKET, BACKUP_S3_KEY_ID and BACKUP_S3_SECRET. Requests are signed with
  AWS Signature Version 4, using the standard library only.
* Any other HTTP endpoint that accepts a PUT per file (WebDAV, a presigned-upload
  proxy): set BACKUP_UPLOAD_URL, and BACKUP_UPLOAD_TOKEN for a bearer token.

With neither set, nothing is uploaded. A failed upload is logged and never raised.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

import aiohttp

from config import (
    BACKUP_S3_BUCKET,
    BACKUP_S3_ENDPOINT,
    BACKUP_S3_KEY_ID,
    BACKUP_S3_PREFIX,
    BACKUP_S3_REGION,
    BACKUP_S3_SECRET,
    BACKUP_UPLOAD_TOKEN,
    BACKUP_UPLOAD_URL,
)

log = logging.getLogger("stormdrive.offsite")
UPLOAD_TIMEOUT = aiohttp.ClientTimeout(total=20 * 60)
UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"  # lets a large file stream without being read twice


def s3_enabled() -> bool:
    return bool(BACKUP_S3_BUCKET and BACKUP_S3_KEY_ID and BACKUP_S3_SECRET)


def enabled() -> bool:
    return s3_enabled() or bool(BACKUP_UPLOAD_URL)


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sign_s3_put(url: str, key_id: str, secret: str, region: str, now: datetime) -> dict[str, str]:
    """Headers for a SigV4-signed PUT of an unsigned payload. ``url`` is the full object URL."""
    parts = urlsplit(url)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date = now.strftime("%Y%m%d")
    headers = {
        "host": parts.netloc,
        "x-amz-content-sha256": UNSIGNED_PAYLOAD,
        "x-amz-date": amz_date,
    }
    signed = ";".join(sorted(headers))
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in sorted(headers))
    canonical_request = "\n".join([
        "PUT", quote(parts.path or "/", safe="/-_.~"), "", canonical_headers, signed, UNSIGNED_PAYLOAD,
    ])
    scope = f"{date}/{region}/s3/aws4_request"
    to_sign = "\n".join([
        "AWS4-HMAC-SHA256", amz_date, scope,
        hashlib.sha256(canonical_request.encode()).hexdigest(),
    ])
    key = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret).encode(), date), region), "s3"), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return {
        "x-amz-date": amz_date,
        "x-amz-content-sha256": UNSIGNED_PAYLOAD,
        "Authorization": (f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, "
                          f"SignedHeaders={signed}, Signature={signature}"),
    }


async def _put(target: str, path: Path, headers: dict[str, str]) -> bool:
    with path.open("rb") as fh:
        async with aiohttp.ClientSession(timeout=UPLOAD_TIMEOUT) as session:
            async with session.put(target, data=fh, headers=headers) as res:
                if res.status >= 300:
                    log.warning("off-site copy of %s failed: HTTP %s", path.name, res.status)
                    return False
    return True


async def upload_snapshot(path: Path) -> bool:
    """PUT one snapshot off-site. Returns True on success. Never raises."""
    if not enabled():
        return False
    try:
        if s3_enabled():
            prefix = f"{BACKUP_S3_PREFIX}/" if BACKUP_S3_PREFIX else ""
            target = f"{BACKUP_S3_ENDPOINT}/{BACKUP_S3_BUCKET}/{prefix}{path.name}"
            headers = {"Content-Type": "application/x-sqlite3"}
            headers.update(sign_s3_put(target, BACKUP_S3_KEY_ID, BACKUP_S3_SECRET, BACKUP_S3_REGION,
                                       datetime.now(timezone.utc)))
            # aiohttp sets Host itself; keep the signed value identical to what it sends.
            headers.pop("host", None)
        else:
            target = f"{BACKUP_UPLOAD_URL.rstrip('/')}/{quote(path.name)}"
            headers = {"Content-Type": "application/x-sqlite3"}
            if BACKUP_UPLOAD_TOKEN:
                headers["Authorization"] = f"Bearer {BACKUP_UPLOAD_TOKEN}"
        return await _put(target, path, headers)
    except (aiohttp.ClientError, OSError):
        log.warning("off-site copy of %s failed", path.name, exc_info=True)
        return False
