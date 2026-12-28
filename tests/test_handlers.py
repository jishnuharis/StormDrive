"""Handler-level tests using a fake bot and fake callback queries.

The config module reads environment variables at import time, so they are set
before anything from the bot package is imported.
"""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def bot_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST")
    monkeypatch.setenv("ARCHIVE_CHAT_ID", "-1001")
    monkeypatch.setenv("OWNER_ID", "42")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "stormdrive.sqlite"))
    for name in list(sys.modules):
        if name in {"config", "views", "cards", "archive", "handlers", "media", "disk_report",
                    "session", "screens", "uploads", "sharing", "commands", "actions", "router", "textinput"}:
            del sys.modules[name]
    yield tmp_path


class FakeBot:
    def __init__(self):
        self.calls = []
        self._next = 5000

    def _msg(self, **kw):
        self._next += 1
        return SimpleNamespace(message_id=self._next, **kw)

    async def send_message(self, chat_id, text, **kw):
        self.calls.append(("send_message", chat_id, text))
        return self._msg()

    async def send_photo(self, chat_id, photo=None, **kw):
        self.calls.append(("send_photo", chat_id))
        return self._msg(photo=[SimpleNamespace(file_id=f"fid-{self._next}")])

    async def delete_message(self, chat_id, message_id):
        self.calls.append(("delete_message", chat_id, message_id))

    async def copy_message(self, chat_id, from_chat_id, message_id):
        self.calls.append(("copy_message", chat_id, from_chat_id, message_id))
        return self._msg()

    async def forward_message(self, chat_id, from_chat_id, message_id, **kw):
        self.calls.append(("forward_message", chat_id, from_chat_id, message_id))
        video = SimpleNamespace(file_size=2048, file_unique_id="fwd-u", duration=75, file_id="fwd-f",
                                thumbnail=SimpleNamespace(file_id="thumb-fwd"))
        return self._msg(video=video, photo=None, document=None, audio=None, voice=None, sticker=None)

    async def edit_message_media(self, chat_id, message_id, media, reply_markup=None):
        self.calls.append(("edit_message_media", chat_id, message_id))
        return True

    async def get_file(self, file_id):
        raise RuntimeError("no network in tests")


class FakeQuery:
    def __init__(self, data, uid=42, chat_id=42):
        self.data = data
        self.from_user = SimpleNamespace(id=uid)
        self.message = SimpleNamespace(chat=SimpleNamespace(id=chat_id))
        self.alerts = []
        self.edits = []

    async def answer(self, text=None, show_alert=False):
        if show_alert and text:
            self.alerts.append(text)

    async def edit_message_text(self, text, **kw):
        self.edits.append(text)


def make_context(store, bot):
    return SimpleNamespace(bot=bot, bot_data={"store": store}, args=[])


def make_store(tmp_path):
    from store import Store

    store = Store(tmp_path / "t.sqlite")
    store.create_folder("Root/Work")
    store.add_file({"message_id": 1, "filename": "a.pdf", "folder": "Root", "type": "document",
                    "stored_at": "2026-12-20T10:00:00+05:30", "file_size": 10, "file_unique_id": "u1"})
    store.add_file({"message_id": 2, "filename": "clip.mp4", "folder": "Root/Work", "type": "video",
                    "stored_at": "2026-12-21T10:00:00+05:30", "file_size": 20, "duration": 75,
                    "file_unique_id": "u2"})
    store.add_file({"message_id": 3, "filename": "notes.txt", "folder": "Root/Work", "type": "document",
                    "stored_at": "2026-12-22T10:00:00+05:30", "file_size": 5, "file_unique_id": "u3"})
    return store


def run(coro):
    return asyncio.run(coro)


def test_folder_navigation_uses_index_not_name(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    bot = FakeBot()
    ctx = make_context(store, bot)
    q = FakeQuery("m:browse")
    run(handlers.on_callback(SimpleNamespace(callback_query=q), ctx))
    st = handlers.st_for(42)
    assert st["children"] == ["Work"]
    q2 = FakeQuery("cd:0")
    run(handlers.on_callback(SimpleNamespace(callback_query=q2), ctx))
    assert handlers.st_for(42)["path"] == "Root/Work"
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("up")), ctx))
    assert handlers.st_for(42)["path"] == "Root"


def test_unauthorised_user_is_refused(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    ctx = make_context(store, FakeBot())
    q = FakeQuery("m:browse", uid=999)
    run(handlers.on_callback(SimpleNamespace(callback_query=q), ctx))
    assert 42 not in handlers.user_state or handlers.user_state[42]["path"] == "Root"
    assert q.alerts == ["⛔ Unauthorized."]


def test_selection_then_bulk_favourite(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    ctx = make_context(store, FakeBot())
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("m:browse")), ctx))
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("sel:on")), ctx))
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("sel:1")), ctx))
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("sel:2")), ctx))
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("mb:fav")), ctx))
    assert store.get_file(1)["favourite"] is True
    assert store.get_file(2)["favourite"] is True
    assert store.get_file(3)["favourite"] is False


def test_move_selected_files_to_folder(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    ctx = make_context(store, FakeBot())
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("mov:1")), ctx))
    assert handlers.st_for(42)["mode"] == "move"
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("cd:0")), ctx))
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("act:here")), ctx))
    assert store.get_file(1)["folder"] == "Root/Work"
    assert handlers.st_for(42)["mode"] == "browse"


def test_delete_goes_to_trash_and_restore_brings_it_back(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    ctx = make_context(store, FakeBot())
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("del:1")), ctx))
    assert store.get_file(1)["deleted_at"] is not None
    assert all(f["message_id"] != 1 for f in store.list_files("Root"))
    run(handlers.on_callback(SimpleNamespace(callback_query=FakeQuery("trs:1")), ctx))
    assert store.get_file(1)["deleted_at"] is None
    assert store.get_file(1)["folder"] == "Root"


def test_search_scopes_to_folder_and_filters(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    ctx = make_context(store, FakeBot())
    st = handlers.st_for(42)
    st.update(pending="search", pending_data="Root/Work")

    class Msg:
        text = "t"
        def __init__(self):
            self.replies = []
        async def reply_text(self, text, **kw):
            self.replies.append(text)

    update = SimpleNamespace(effective_user=SimpleNamespace(id=42), effective_chat=SimpleNamespace(id=42),
                             message=Msg())
    run(handlers.on_text(update, ctx))
    names = [r["filename"] for r in handlers.st_for(42)["results"]]
    assert names == ["notes.txt"]
    assert handlers.st_for(42)["rhere"] == "Root/Work"


def _browse_state(path="Root/Work"):
    return {"mode": "browse", "path": path, "sort": "newest", "page": 0, "cpage": 0,
            "multi": False, "selected": set(), "card_msgs": [], "children": [], "view_ids": []}


def test_browse_sheet_sends_one_photo_and_edits_it_when_paging(bot_env):
    import cards

    store = make_store(bot_env)
    for n in range(13):  # 15 files in Root/Work, so the folder spans two sheet pages
        store.add_file({"message_id": 100 + n, "filename": f"pic{n}.jpg", "folder": "Root/Work",
                        "type": "image", "stored_at": "2026-12-23T10:00:00+05:30",
                        "file_size": 1, "file_unique_id": f"img{n}"})
    bot = FakeBot()
    st = _browse_state()
    run(cards.show_browse(bot, 42, store, st, None))
    kinds = [c[0] for c in bot.calls]
    assert kinds.count("send_photo") == 1
    assert len(st["card_msgs"]) == 1
    assert len(st["view_ids"]) == 15

    st["cpage"] = 1
    run(cards.show_browse(bot, 42, store, st, None))
    kinds = [c[0] for c in bot.calls]
    assert kinds.count("send_photo") == 1          # paging never sends a new photo
    assert kinds.count("edit_message_media") == 1
    assert st["cpage"] == 1


def test_browse_from_menu_replaces_old_sheet(bot_env):
    import cards

    store = make_store(bot_env)
    bot = FakeBot()
    st = _browse_state("Root")
    st["card_msgs"] = [4000]
    menu_query = SimpleNamespace(message=SimpleNamespace(photo=[], message_id=3999))
    run(cards.show_browse(bot, 42, store, st, menu_query))
    kinds = [c[0] for c in bot.calls]
    assert ("delete_message", 42, 4000) in bot.calls    # old sheet removed
    assert ("delete_message", 42, 3999) in bot.calls    # menu message removed
    assert kinds.count("send_photo") == 1
    assert st["card_msgs"] == [st["card_msgs"][0]] and len(st["card_msgs"]) == 1


def test_browse_caption_and_buttons_include_folders_and_controls(bot_env):
    import cards

    store = make_store(bot_env)
    st = _browse_state("Root")
    photo, caption, kb = run(cards.build_browse(FakeBot(), store, st))
    buttons = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert any(c.startswith("cd:") for c in buttons)        # folder navigation
    assert "sh:here" in buttons and "sel:on" in buttons      # search and select
    assert "menu" in buttons
    assert "Work" in caption or "Root" in caption

def test_store_mode_media_is_saved_in_open_folder(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    bot = FakeBot()
    ctx = make_context(store, bot)
    st = handlers.st_for(42)
    st.update(mode="store", path="Root/Work")

    doc = SimpleNamespace(file_name="report.pdf", file_unique_id="new-1", file_size=99,
                          thumbnail=None, file_id="docid")
    msg = SimpleNamespace(caption=None, document=doc, video=None, audio=None, voice=None,
                          sticker=None, photo=None, chat=SimpleNamespace(id=42), message_id=77,
                          from_user=SimpleNamespace(id=42))

    async def reply_text(text, **kw):
        return None

    msg.reply_text = reply_text
    update = SimpleNamespace(effective_user=SimpleNamespace(id=42), effective_chat=SimpleNamespace(id=42),
                             message=msg)
    async def go():
        await handlers.on_media(update, ctx)
        await handlers.drain_uploads()

    run(go())
    saved = store.get_file(5001) or store.get_file(5002)
    assert saved is not None
    assert saved["folder"] == "Root/Work"
    assert saved["filename"] == "report.pdf"
    assert saved["type"] == "document"


def test_duplicate_is_flagged_before_storing(bot_env):
    import handlers

    handlers.user_state.clear()
    store = make_store(bot_env)
    bot = FakeBot()
    ctx = make_context(store, bot)
    st = handlers.st_for(42)
    st.update(mode="store", path="Root")
    replies = []

    async def reply_text(text, **kw):
        replies.append(text)

    doc = SimpleNamespace(file_name="again.pdf", file_unique_id="u1", file_size=1, thumbnail=None, file_id="x")
    msg = SimpleNamespace(caption=None, document=doc, video=None, audio=None, voice=None, sticker=None,
                          photo=None, chat=SimpleNamespace(id=42), message_id=88,
                          from_user=SimpleNamespace(id=42), reply_text=reply_text)
    run(handlers.store_media(ctx, msg, "Root"))
    assert any("already in the archive" in c[2] for c in bot.calls if c[0] == "send_message")
    assert len(handlers.dup_queue.pop(42)["items"]) == 1
    assert not any(c[0] == "copy_message" for c in bot.calls)


def test_backfill_reads_details_from_forwarded_video(bot_env):
    import archive

    store = make_store(bot_env)
    bot = FakeBot()
    ctx = make_context(store, bot)
    replies = []

    async def reply_text(text, **kw):
        replies.append(text)
        return SimpleNamespace(edit_text=lambda t, **k: _noop(replies, t))

    msg = SimpleNamespace(reply_text=reply_text)
    update = SimpleNamespace(effective_user=SimpleNamespace(id=42), message=msg)
    async def go():
        await archive.backfill_command(update, ctx)
        await archive._backfill_task

    run(go())

    rec = store.get_file(2)  # clip.mp4 has no thumb_file_id, so it is a backfill candidate
    assert rec["file_size"] == 2048
    assert rec["thumb_file_id"] == "thumb-fwd"
    assert rec["duration"] == 75
    assert ("forward_message", 42, -1001, 2) in bot.calls
    assert any(c[0] == "delete_message" for c in bot.calls)  # temporary copy is cleaned up


async def _noop(replies, text):
    replies.append(text)


def test_browse_has_one_button_per_file_up_to_twelve(bot_env):
    import cards
    import handlers

    store = make_store(bot_env)
    for i in range(100, 130):
        store.add_file({"message_id": i, "filename": f"f{i}.txt", "folder": "Root", "type": "document",
                        "stored_at": "2026-12-23T10:00:00+05:30", "file_size": 1, "file_unique_id": f"x{i}"})
    st = handlers.fresh_state()
    _, caption, kb = run(cards.build_browse(FakeBot(), store, st))
    files = [row for row in kb.inline_keyboard if row[0].callback_data.startswith("fi:")]
    assert len(files) == 12 and all(len(row) == 1 for row in files)
    assert len(caption) <= cards.CAPTION_LIMIT


def test_backfill_adds_the_extension_of_a_saved_sticker(bot_env):
    import archive

    store = make_store(bot_env)
    store.add_file({"message_id": 950, "filename": "sticker_950", "folder": "Root", "type": "sticker"})
    bot = FakeBot()
    sticker = SimpleNamespace(file_id="s", file_unique_id="su", file_size=5, thumbnail=None,
                              is_animated=False, is_video=True)

    async def forward(**kw):
        return SimpleNamespace(message_id=1, video=None, document=None, audio=None, voice=None,
                               sticker=sticker, photo=[])

    bot.forward_message = forward
    progress = SimpleNamespace(edit_text=lambda text, **kw: _noop([], text))

    run(archive._run_backfill(make_context(store, bot), store, [store.get_file(950)], progress))
    assert store.get_file(950)["extension"] == ".webm"
