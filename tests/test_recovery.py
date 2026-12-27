from types import SimpleNamespace as N

from test_handlers import make_store, run  # noqa: F401


def test_restore_keeps_the_same_store_working(bot_env):
    store = make_store(bot_env)
    store.create_folder("Root/Kept")
    store.replace_database(_copy(store, bot_env / "snap.sqlite"), bot_env / "before.sqlite")
    assert store.folder_exists("Root/Kept")
    assert (bot_env / "before.sqlite").exists()


def _copy(store, dest):
    store.snapshot_to(dest)
    return dest


def test_owner_is_warned_when_the_daily_backup_fails(bot_env, monkeypatch):
    from telegram.error import NetworkError

    import archive

    sent = []

    async def fail(*args, **kwargs):
        raise NetworkError("httpx.ConnectError: ")

    async def send_message(chat_id, text):
        sent.append(text)

    bot = N(send_document=fail, send_message=send_message, delete_message=send_message)
    run(archive.daily_job(N(bot=bot, bot_data={"store": make_store(bot_env)})))
    assert len(sent) == 1 and "daily backup failed" in sent[0]
    assert "httpx" not in sent[0]
