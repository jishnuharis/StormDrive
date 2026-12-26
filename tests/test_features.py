"""Tags, notes, pins, sharing, undo, confirmations, duplicates and uploads."""

import sqlite3
from types import SimpleNamespace as N

from test_handlers import FakeBot, FakeQuery, bot_env, make_context, make_store, run  # noqa: F401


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
        run(handlers.on_callback(N(callback_query=query), ctx))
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
    run(handlers.start_command(update, ctx))
    assert len([c for c in bot.calls if c[0] == "copy_message"]) == 2
    tap("fsrm")
    assert store.get_folder_share("Root/Work") is None


def test_uploads_queue_duplicates_and_keep_one_summary(bot_env):
    handlers, store, bot, ctx, tap, say = setup(bot_env)
    handlers.st_for(42).update(mode="store", path="Root")

    def upload(unique, mid):
        doc = N(file_name=f"{unique}.pdf", file_unique_id=unique, file_size=1, thumbnail=None, file_id="x")
        msg = N(caption=None, document=doc, video=None, audio=None, voice=None, sticker=None,
                photo=None, chat=N(id=42), message_id=mid, from_user=N(id=42))
        run(handlers.on_media(N(effective_user=N(id=42), message=msg), ctx))

    upload("new1", 60)
    upload("u1", 61)
    upload("new2", 62)
    assert store.direct_file_count("Root") == 3
    assert any("Stored 2 files" in c[3] for c in bot.calls if c[0] == "edit_message_text")
    tap("dup:keep")
    assert store.direct_file_count("Root") == 4
    tap("m:dupes")
    tap("dclean")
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
