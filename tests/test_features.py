"""Tags, notes, pins, sharing, undo, confirmations, duplicates and uploads."""

import sqlite3
from types import SimpleNamespace as N

from test_handlers import FakeBot, FakeQuery, make_context, make_store, run  # noqa: F401


class Bot(FakeBot):
    async def get_me(self):
        return N(username="storm_bot")

    async def edit_message_text(self, text, chat_id, message_id, **kw):
        self.calls.append(("edit_message_text", chat_id, message_id, text))


def setup(tmp_path):
    import handlers

    handlers.user_state.clear()
    handlers.dup_queue.clear()
    store, bot = make_store(tmp_path), Bot()
    ctx = make_context(store, bot)

    def tap(data):
        query = FakeQuery(data)
        async def go():
            await handlers.on_callback(N(callback_query=query), ctx)
            await handlers.drain_uploads()

        run(go())
        return query

    def say(text):
        async def reply_text(*a, **k):
            pass

        update = N(effective_user=N(id=42), effective_chat=N(id=42),
                   message=N(text=text, reply_text=reply_text))
        run(handlers.on_text(update, ctx))

    return handlers, store, bot, ctx, tap, say


def test_permanent_and_folder_deletes_need_confirmation_and_undo(bot_env):
    handlers, store, bot, ctx, tap, say = setup(bot_env)
    tap("m:browse")
    tap("cd:0")
    tap("dtree")
    assert store.tree_file_count("Root/Work") == 2
    tap("dtreey")
    assert store.tree_file_count("Root/Work") == 0
    tap("undo")
    assert store.tree_file_count("Root/Work") == 2
    tap("del:1")
    tap("trd:1")
    assert store.get_file(1) is not None
    tap("trdy:1")
    assert store.get_file(1) is None
    tap("del:2")
    tap("trempty")
    assert store.get_file(2) is not None
    tap("trempty_yes")
    assert store.get_file(2) is None


def test_tags_notes_search_pins_and_open_folder(bot_env):
    handlers, store, bot, ctx, tap, say = setup(bot_env)
    tap("tag:2")
    say("College, #receipts")
    tap("note:2")
    say("semester lecture")
    assert store.get_file(2)["tags"] == "college,receipts"
    assert [r["message_id"] for r in store.search("#college")] == [2]
    assert [r["message_id"] for r in store.search("lecture")] == [2]
    tap("m:tags")
    tap("tg:0")
    tap("of:2")
    assert handlers.st_for(42)["path"] == "Root/Work"
    tap("pinf")
    assert store.pins() == ["Root/Work"]
    store.rename_folder("Root/Work", "Root/Study")
    assert store.pins() == ["Root/Study"]
    tap("pin:0")
    assert handlers.st_for(42)["path"] == "Root/Study"
    tap("sort:size")
    assert handlers.st_for(42)["view_ids"] == [2, 3]


def test_file_and_folder_shares(bot_env):
    handlers, store, bot, ctx, tap, say = setup(bot_env)
    assert "How long" in tap("share:1").edits[-1]
    assert "start=f_" in tap("mk:1:168:1").edits[-1]
    token = store.get_file(1)["share_token"]

    async def reply_text(*a, **k):
        pass

    update = N(effective_chat=N(id=7), effective_user=N(id=7), message=N(reply_text=reply_text))
    ctx.args = [f"f_{token}"]
    run(handlers.start_command(update, ctx))
    assert store.find_by_share_token(token) is None

    tap("m:browse")
    tap("cd:0")
    tap("fsh")
    tap("fsmk:24:0")
    ctx.args = [f"d_{store.get_folder_share('Root/Work')['token']}"]
    bot.calls.clear()
    tasks = []
    ctx.application = N(create_task=lambda coro, update=None: tasks.append(coro))

    async def open_folder_link():
        await handlers.start_command(update, ctx)
        assert not bot.calls  # the handler returns before any file is sent
        await tasks.pop()
        await handlers.start_command(update, ctx)  # again at once: refused
        assert not tasks

    run(open_folder_link())
    assert len([c for c in bot.calls if c[0] == "copy_message"]) == 2
    tap("fsrm")
    assert store.get_folder_share("Root/Work") is None


def test_uploads_queue_duplicates_and_keep_one_summary(bot_env):
    handlers, store, bot, ctx, tap, say = setup(bot_env)
    handlers.st_for(42).update(mode="store", path="Root")

    def message(unique, mid):
        doc = N(file_name=f"{unique}.pdf", file_unique_id=unique, file_size=1, thumbnail=None, file_id="x")
        msg = N(caption=None, document=doc, video=None, audio=None, voice=None, sticker=None,
                photo=None, chat=N(id=42), message_id=mid, from_user=N(id=42))
        return N(effective_user=N(id=42), message=msg)

    async def upload_all():
        for unique, mid in (("new1", 60), ("u1", 61), ("new2", 62)):
            await handlers.on_media(message(unique, mid), ctx)
        await handlers.drain_uploads()

    run(upload_all())
    assert store.direct_file_count("Root") == 3
    assert any("Stored 2/3" in c[3] for c in bot.calls if c[0] == "edit_message_text")
    tap("dup:keep")
    assert store.direct_file_count("Root") == 4
    tap("m:dupes")
    tap("dclean")
    tap("dcleany")
    assert store.direct_file_count("Root") == 3
    tap("undo")
    assert store.direct_file_count("Root") == 4


def test_old_database_gains_new_columns(tmp_path):
    from store import SCHEMA, Store

    db = tmp_path / "old.sqlite"
    conn = sqlite3.connect(db)
    old = SCHEMA.replace(",\n    tags            TEXT,\n    note            TEXT,\n    share_once      INTEGER", "")
    conn.executescript(old)
    conn.close()
    store = Store(db)
    store.add_file({"message_id": 1, "filename": "a", "folder": "Root", "type": "other"})
    store.set_tags(1, ["x"])
    assert store.get_file(1)["tags"] == "x"


def test_flood_limit_is_waited_out_and_failures_are_listed(bot_env, monkeypatch):
    from telegram.error import RetryAfter

    handlers, store, bot, ctx, tap, say = setup(bot_env)
    handlers.st_for(42).update(mode="store", path="Root")
    real_copy, waits, seen = bot.copy_message, [], []

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def flaky(chat_id, from_chat_id, message_id):
        seen.append(message_id)
        if message_id == 60 and seen.count(60) == 1:
            raise RetryAfter(30)
        if message_id == 61:
            raise RuntimeError("boom")
        return await real_copy(chat_id, from_chat_id, message_id)

    monkeypatch.setattr(handlers.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(bot, "copy_message", flaky)

    async def go():
        for mid in (60, 61):
            doc = N(file_name=f"f{mid}.pdf", file_unique_id=f"n{mid}", file_size=1, thumbnail=None, file_id="x")
            msg = N(caption=None, document=doc, video=None, audio=None, voice=None, sticker=None,
                    photo=None, chat=N(id=42), message_id=mid, from_user=N(id=42))
            await handlers.on_media(N(effective_user=N(id=42), message=msg), ctx)
        await handlers.drain_uploads()

    before = store.direct_file_count("Root")
    run(go())
    assert waits == [31]
    assert store.direct_file_count("Root") == before + 1
    last = [c for c in bot.calls if c[0] in ("send_message", "edit_message_text")][-1]
    assert "f61.pdf" in last[-1] and "Stored 1/2" in last[-1]


def test_prompt_and_answer_are_deleted(bot_env):
    handlers, store, bot, ctx, tap, say = setup(bot_env)
    tap("m:browse")
    tap("newf")
    handlers.st_for(42)["prompt_ids"] = [prompt := 777]
    say("Fresh")
    assert ("delete_message", 42, prompt) in bot.calls
    assert bot.calls[-1][0] == "send_photo"


def test_extension_is_guessed_and_added_only_when_missing(bot_env):
    from types import SimpleNamespace as N

    from media import download_name, guess_extension

    assert guess_extension("notes", "document", N(file_name="notes.DOCX")) == ".docx"
    assert guess_extension("x", "document", N(mime_type="application/pdf")) == ".pdf"
    assert guess_extension("x", "document", N(mime_type="application/octet-stream")) == ""
    assert guess_extension("sticker_1", "sticker", N(is_animated=True)) == ".tgs"
    assert guess_extension("sticker_1", "sticker", N(is_video=True)) == ".webm"
    assert guess_extension("sticker_1", "sticker", N()) == ".webp"
    assert download_name({"filename": "photo.jpg", "extension": ".jpg"}) == "photo.jpg"
    assert download_name({"filename": "report v1.2", "extension": ".pdf"}) == "report v1.2.pdf"
    assert download_name({"filename": "LICENSE", "extension": ""}) == "LICENSE"
    store = make_store(bot_env)
    store.add_file({"message_id": 900, "filename": "s", "folder": "Root", "type": "sticker", "extension": ".webp"})
    assert store.get_file(900)["extension"] == ".webp"
