import json

import pytest

from test_handlers import bot_env, run  # noqa: F401


def test_json_is_imported_only_once(bot_env, tmp_path):
    import main
    from store import Store

    legacy = tmp_path / "old.json"
    legacy.write_text(json.dumps({"5": {"filename": "a.pdf", "folder": "Root"}}))
    store = Store(tmp_path / "new.sqlite")
    main.import_legacy_once(store, legacy)
    store.hard_delete_file(5)
    main.import_legacy_once(store, legacy)
    assert store.get_file(5) is None


def test_broken_database_without_backup_is_left_alone(bot_env):
    import main

    for old in main.BACKUP_DIR.glob("*.sqlite"):
        old.unlink()
    main.DB_FILE.write_bytes(b"not a database" * 100)
    with pytest.raises(SystemExit):
        main.open_store()
    assert main.DB_FILE.read_bytes().startswith(b"not a database")


def test_queued_upload_survives_a_restart(bot_env, monkeypatch):
    import datetime
    from types import SimpleNamespace as N

    from telegram import Chat, Document, Message

    import handlers
    import uploadq
    import uploads

    msg = Message(7, datetime.datetime.now(datetime.timezone.utc), Chat(1, "private"),
                  document=Document("fid", "uniq", file_name="a.pdf"))
    uploadq.add(msg.to_json(), "Root", False)
    stored = []

    async def fake_store(ctx, message, folder, force, progress):
        stored.append((message.message_id, folder))

    monkeypatch.setattr(uploads, "store_media", fake_store)

    async def go():
        await handlers.resume_uploads(N(bot=None, bot_data={}))
        await handlers.drain_uploads()

    run(go())
    assert stored == [(7, "Root")]
    assert uploadq.pending() == []
