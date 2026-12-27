"""Off-site backup copies, with the network replaced by a fake."""

import asyncio
from datetime import datetime, timezone

import aiohttp


def load(monkeypatch, **settings):
    import offsite

    for name in ("BACKUP_S3_BUCKET", "BACKUP_S3_KEY_ID", "BACKUP_S3_SECRET", "BACKUP_S3_PREFIX",
                 "BACKUP_UPLOAD_URL", "BACKUP_UPLOAD_TOKEN"):
        monkeypatch.setattr(offsite, name, settings.get(name, ""))
    return offsite


def capture(monkeypatch, offsite, result=True, error=None):
    sent = []

    async def put(target, path, headers):
        if error:
            raise error
        sent.append((target, headers))
        return result

    monkeypatch.setattr(offsite, "_put", put)
    return sent


def test_nothing_is_sent_without_a_target(monkeypatch, tmp_path):
    offsite = load(monkeypatch)
    sent = capture(monkeypatch, offsite)
    assert asyncio.run(offsite.upload_snapshot(tmp_path / "a.sqlite")) is False
    assert not sent


def test_plain_put_quotes_the_name_and_sends_the_token(monkeypatch, tmp_path):
    offsite = load(monkeypatch, BACKUP_UPLOAD_URL="https://host/b/", BACKUP_UPLOAD_TOKEN="t")
    sent = capture(monkeypatch, offsite)
    assert asyncio.run(offsite.upload_snapshot(tmp_path / "a b.sqlite")) is True
    assert sent[0][0] == "https://host/b/a%20b.sqlite"
    assert sent[0][1]["Authorization"] == "Bearer t"


def test_s3_put_is_signed_and_prefixed(monkeypatch, tmp_path):
    offsite = load(monkeypatch, BACKUP_S3_BUCKET="bk", BACKUP_S3_KEY_ID="id", BACKUP_S3_SECRET="s",
                   BACKUP_S3_PREFIX="daily")
    sent = capture(monkeypatch, offsite)
    assert asyncio.run(offsite.upload_snapshot(tmp_path / "a.sqlite")) is True
    target, headers = sent[0]
    assert target.endswith("/bk/daily/a.sqlite")
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=id/")
    assert "host" not in headers


def test_network_errors_are_reported_not_raised(monkeypatch, tmp_path):
    offsite = load(monkeypatch, BACKUP_UPLOAD_URL="https://host")
    capture(monkeypatch, offsite, error=aiohttp.ClientError("down"))
    assert asyncio.run(offsite.upload_snapshot(tmp_path / "a.sqlite")) is False


def test_signature_depends_on_the_secret(monkeypatch):
    offsite = load(monkeypatch)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    one = offsite.sign_s3_put("https://h/b/k", "id", "one", "r", now)
    two = offsite.sign_s3_put("https://h/b/k", "id", "two", "r", now)
    assert one["Authorization"] != two["Authorization"]
