"""Backup health, catch-up backup and the extra report figures."""

import io
from types import SimpleNamespace as N

from PIL import Image

from test_handlers import FakeBot, bot_env, make_store, run  # noqa: F401


class Bot(FakeBot):
    async def send_document(self, chat_id, document, filename, caption):
        self.calls.append(("send_document", chat_id, filename))


def test_catch_up_backup_fills_health_once(bot_env):
    import archive

    store, bot = make_store(bot_env), Bot()
    ctx = N(bot=bot, bot_data={"store": store})
    assert archive.backup_health() == ["missing"] * 5
    run(archive.catch_up_job(ctx))
    run(archive.catch_up_job(ctx))
    assert [c[0] for c in bot.calls] == ["send_document"]
    assert archive.backup_health() == ["ok"] + ["missing"] * 4
    archive.make_snapshot(store, "manual")
    assert archive.backup_health().count("ok") >= 1


def test_report_includes_new_figures(bot_env):
    import archive

    store = make_store(bot_env)
    store.set_tags(2, ["x"])
    store.toggle_pin("Root/Work")
    store.create_folder_share("Root/Work", 1)
    store.trash_file(1)
    data = archive.disk_data(store)
    assert (data["trash_count"], data["tagged"], data["pinned"], data["folder_links"]) == (1, 1, 1, 1)
    png = archive.render_disk_report(data)
    open("/tmp/report.png", "wb").write(png)
    assert Image.open(io.BytesIO(png)).size[0] > 0
