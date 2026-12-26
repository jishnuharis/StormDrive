import json

import pytest

from migrate import migrate_from_json
from store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "meta.sqlite3")
    yield s
    s.close()


LEGACY = {
    "101": {
        "filename": "report.pdf",
        "folder": "Root/Work/2024",
        "type": "document",
        "stored_at": "2024-08-01T09:00:00Z",
        "file_size": 204800,
        "favourite": True,
    },
    "102": {
        "filename": "clip.mp4",
        "folder": "Root",
        "type": "video",
        "stored_at": "2024-08-02T14:30:00+05:30",
        "file_size": None,
        "favourite": False,
        "share_token": "abc123",
    },
    "103": {
        "filename": "naive.txt",
        "folder": "Work",
        "type": "document",
        "stored_at": "2024-08-03T10:00:00",
        "file_size": 12,
    },
    "not-a-number": {"filename": "skip.me"},
    "104": "not a dict",
}


def write_legacy(path, data=LEGACY):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_missing_file_returns_zero(store, tmp_path):
    assert migrate_from_json(tmp_path / "nope.json", store) == 0


def test_invalid_json_returns_zero_and_leaves_store_untouched(store, tmp_path):
    bad = tmp_path / "metadata.json"
    bad.write_text("{not json", encoding="utf-8")
    assert migrate_from_json(bad, store) == 0
    assert store.all_files(include_trashed=True) == []


def test_non_dict_json_returns_zero(store, tmp_path):
    arr = tmp_path / "metadata.json"
    arr.write_text("[1, 2]", encoding="utf-8")
    assert migrate_from_json(arr, store) == 0


def test_imports_records_with_timezone_conversion(store, tmp_path):
    path = write_legacy(tmp_path / "metadata.json")
    assert migrate_from_json(path, store) == 3

    first = store.get_file(101)
    assert first["folder"] == "Root/Work/2024"
    assert first["favourite"] is True
    assert first["file_size"] == 204800
    # UTC 09:00 becomes IST 14:30
    assert first["stored_at"] == "2024-08-01T14:30:00+05:30"

    second = store.get_file(102)
    assert second["stored_at"] == "2024-08-02T14:30:00+05:30"
    assert second["file_size"] is None
    assert second["share_token"] == "abc123"
    assert store.find_by_share_token("abc123")["message_id"] == 102

    third = store.get_file(103)
    # naive timestamps were written as UTC by the old bot
    assert third["stored_at"] == "2024-08-03T15:30:00+05:30"
    assert third["folder"] == "Root/Work"


def test_migration_is_idempotent(store, tmp_path):
    path = write_legacy(tmp_path / "metadata.json")
    assert migrate_from_json(path, store) == 3
    assert migrate_from_json(path, store) == 0
    assert len(store.all_files()) == 3


def test_backup_is_created_once_and_original_untouched(store, tmp_path):
    path = write_legacy(tmp_path / "metadata.json")
    original = path.read_text(encoding="utf-8")
    migrate_from_json(path, store)
    backup = tmp_path / "metadata.pre-sqlite.bak.json"
    assert backup.exists()
    assert path.read_text(encoding="utf-8") == original

    backup.write_text("sentinel", encoding="utf-8")
    migrate_from_json(path, store)
    assert backup.read_text(encoding="utf-8") == "sentinel"
