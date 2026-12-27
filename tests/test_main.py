"""Start-up recovery: a damaged database is restored, never silently replaced."""

import sys

import pytest


def load(monkeypatch, tmp_path):
    sys.modules.pop("main", None)
    import main

    monkeypatch.setattr(main, "DB_FILE", tmp_path / "db.sqlite")
    monkeypatch.setattr(main, "BACKUP_DIR", tmp_path / "backups")
    (tmp_path / "backups").mkdir(exist_ok=True)
    return main


def test_damaged_database_is_restored_and_kept_aside(monkeypatch, tmp_path):
    main = load(monkeypatch, tmp_path)
    good = main.Store(tmp_path / "backups" / "stormdrive-1.sqlite")
    good.create_folder("Root/Kept")
    good.close()
    main.DB_FILE.write_bytes(b"not a database" * 100)
    store = main.open_store()
    assert store.folder_exists("Root/Kept")
    assert list(tmp_path.glob("db.sqlite.broken-*"))


def test_damaged_database_without_a_backup_stops(monkeypatch, tmp_path):
    main = load(monkeypatch, tmp_path)
    main.DB_FILE.write_bytes(b"not a database" * 100)
    with pytest.raises(SystemExit):
        main.open_store()
    assert main.DB_FILE.read_bytes().startswith(b"not a database")
