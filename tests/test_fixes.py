"""Open prompts, permanent delete, search index, saved menu state and large files."""

import asyncio
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, MagicMock

from telegram.error import BadRequest

from test_miniapp import SIGNED, TOKEN


def make_store(folder):
    from store import Store

    return Store(folder / "fixes.sqlite")


def _record(mid, name, **extra):
    return {"message_id": mid, "filename": name, "folder": "Root", "type": "document", **extra}


def test_a_button_press_drops_the_open_prompt(bot_env):
    import router
    import session

    store = make_store(bot_env)
    store.add_file(_record(5, "report.pdf"))
    ctx = N(bot=AsyncMock(), bot_data={"store": store})

    def tap(data):
        query = N(data=data, from_user=N(id=42), answer=AsyncMock(), edit_message_text=AsyncMock(),
                  message=N(chat=N(id=42), message_id=9, photo=None))
        asyncio.run(router.on_callback(N(callback_query=query), ctx))

    tap("ren:5")
    assert session.st_for(42)["pending"] == "rename_file"
    tap("fi:5")  # the Cancel button
    assert session.st_for(42)["pending"] is None


def test_search_index_follows_changes(bot_env):
    store = make_store(bot_env)
    store.add_file(_record(1, "Holiday photo.jpg", tags="goa,trip"))
    store.add_file(_record(2, "notes.txt", note="Holiday plan"))
    assert {r["message_id"] for r in store.search("holiday")} == {1, 2}
    assert [r["message_id"] for r in store.search("go")] == [1]  # too short for the index
    store.update_file(1, filename="beach.jpg")
    assert [r["message_id"] for r in store.search("holiday")] == [2]
    store.add_file(_record(2, "other.txt"))  # replaces the row
    assert store.search("holiday") == []
    store.trash_file(1)
    assert store.search("beach") == []
    store.restore_file(1)
    store.hard_delete_file(1)
    assert store.search("beach") == []
    store._conn.execute("INSERT INTO files_fts(files_fts, rank) VALUES ('integrity-check', 1)")


def test_existing_database_is_indexed_when_opened(bot_env):
    from store import Store

    store = make_store(bot_env)
    store.add_file(_record(1, "quarterly.pdf"))
    for name in ("files_fts_add", "files_fts_drop", "files_fts_change"):
        store._conn.execute(f"DROP TRIGGER {name}")
    store._conn.execute("DROP TABLE files_fts")
    path = store.db_path
    store.close()
    assert [r["message_id"] for r in Store(path).search("quarter")] == [1]


def test_files_telegram_will_not_delete_stay_in_trash(bot_env):
    import services

    store = make_store(bot_env)
    for mid in (1, 2, 3):
        store.add_file(_record(mid, f"{mid}.pdf"))
        store.trash_file(mid)

    async def delete_message(chat_id, message_id):
        if message_id == 2:
            raise BadRequest("Message can't be deleted")
        if message_id == 3:
            raise BadRequest("Message to delete not found")

    deleted, kept = asyncio.run(services.delete_forever(
        N(delete_message=delete_message), -100, store, [1, 2, 3]))
    assert deleted == [1, 3] and kept == [2]
    assert [r["message_id"] for r in store.list_trash()] == [2]


def test_menu_state_survives_a_restart(bot_env):
    import session
    from telegram import InlineKeyboardButton as B

    session.user_state.clear()
    st = session.st_for(42)
    st.update(path="Root/College", multi=True, selected={3, 4}, results=[{"message_id": 3}],
              rextra=[[B("Back", callback_data="m:tags")]])
    session.save_state()
    session.user_state.clear()
    session.load_state()
    back = session.st_for(42)
    assert back["path"] == "Root/College" and back["selected"] == {3, 4}
    assert back["rextra"][0][0].callback_data == "m:tags"


def test_large_upload_goes_over_mtproto_in_the_background(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp
    import mtproto
    import web.uploads

    monkeypatch.setattr(mtproto, "enabled", lambda: True)
    monkeypatch.setattr(web.uploads, "MAX_UPLOAD", 4)  # so that 8 bytes counts as large
    sent = {}

    async def save_part(_file_id, _index, _total, data, _big):
        sent["data"] = data

    async def send_parts(_file_id, _total, name, _big):
        sent["name"] = name
        return 900

    monkeypatch.setattr(mtproto, "save_part", save_part)
    monkeypatch.setattr(mtproto, "send_parts", send_parts)
    document = N(file_name="big.bin", file_unique_id="u9", file_id="f9", file_size=8,
                 thumbnail=None, mime_type="application/octet-stream")
    copy = N(message_id=901, document=None, video=document)
    bot = MagicMock(forward_message=AsyncMock(return_value=copy), delete_message=AsyncMock())
    store = make_store(bot_env)
    app = miniapp.build_web_app(bot, store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            started = await client.post("/api/upload/start", headers=SIGNED,
                                        json={"name": "big.bin", "size": 8, "folder": "Root"})
            sid = (await started.json())["id"]
            await client.post(f"/api/upload/{sid}/chunk?offset=0", data=b"12345678",
                              headers={**SIGNED, "Content-Type": "application/octet-stream"})
            statuses = []
            for _ in range(50):
                done = await client.post(f"/api/upload/{sid}/finish", json={}, headers=SIGNED)
                statuses.append(done.status)
                if done.status != 202:
                    break
                await asyncio.sleep(0.02)
            return statuses

    statuses = asyncio.run(go())
    assert statuses[0] == 202 and statuses[-1] == 200
    assert sent == {"data": b"12345678", "name": "big.bin"}
    assert store.get_file(900)["send_file_id"] == "f9"
    bot.delete_message.assert_awaited_once_with(chat_id=bot_env_chat(), message_id=901)


def bot_env_chat():
    import config

    return config.ARCHIVE_CHAT_ID


def test_videos_over_the_cache_limit_stream_by_range(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp
    import mtproto

    content = b"0123456789"

    async def size_of(mid):
        return len(content)

    async def iter_bytes(mid, start, end):
        yield content[start:end + 1]

    monkeypatch.setattr(mtproto, "enabled", lambda: True)
    monkeypatch.setattr(mtproto, "size_of", size_of)
    monkeypatch.setattr(mtproto, "iter_bytes", iter_bytes)
    store = make_store(bot_env)
    store.add_file(_record(7, "long.mp4", type="video", file_size=500 * 1024 * 1024,
                           send_file_id="x", send_kind="video"))
    app = miniapp.build_web_app(MagicMock(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            issued = await client.post("/api/stream-token", json={"id": 7}, headers=SIGNED)
            cookie = f"sd_play_7={issued.cookies['sd_play_7'].value}"
            part = await client.get("/stream/7", headers={"Cookie": cookie, "Range": "bytes=2-4"})
            return part.status, part.headers["Content-Range"], await part.read()

    assert asyncio.run(go()) == (206, "bytes 2-4/10", b"234")


def test_mtproto_ranges_are_trimmed_to_what_was_asked(bot_env, monkeypatch):
    import mtproto

    content = bytes(range(40))
    monkeypatch.setattr(mtproto, "CHUNK", 8)

    class Client:
        async def iter_download(self, media, offset, request_size, file_size):
            assert offset % request_size == 0
            for at in range(offset, len(content), request_size):
                yield content[at:at + request_size]

    async def message(mid):
        return Client(), N(media=None, file=N(size=len(content)))

    monkeypatch.setattr(mtproto, "_message", message)

    async def read(start, end):
        return b"".join([piece async for piece in mtproto.iter_bytes(1, start, end)])

    for start, end in ((0, 39), (5, 5), (7, 8), (13, 30), (32, 39)):
        assert asyncio.run(read(start, end)) == content[start:end + 1]


def test_main_wires_every_handler_and_ignores_edits_and_group_posts(bot_env, monkeypatch):
    import datetime

    from telegram import Chat, Document, Message, MessageEntity, Update, User
    from telegram.ext import Application

    import main

    built = {}
    monkeypatch.setattr(Application, "run_polling", lambda self, **kw: built.update(app=self))
    main.main()

    def update(kind="message", chat="private", **content):
        message = Message(1, datetime.datetime.now(datetime.timezone.utc), Chat(42, chat),
                          from_user=User(42, "owner", False), **content)
        message.set_bot(N(username="storm_bot"))
        return Update(1, **{kind: message})

    def takes(name, item):
        return any(h.check_update(item) not in (None, False)
                   for h in built["app"].handlers[0] if getattr(h.callback, "__name__", "") == name)

    document = {"document": Document("f", "u")}
    assert takes("on_media", update(**document))
    assert not takes("on_media", update(chat="supergroup", **document))
    assert not takes("on_media", update("edited_message", **document))
    assert takes("on_text", update(text="hi"))
    assert not takes("on_text", update("edited_message", text="hi"))
    command = {"text": "/check", "entities": [MessageEntity("bot_command", 0, 6)]}
    assert not takes("check_command", update("edited_message", **command))
    assert set(built["app"].handlers) == {-1, 0, 10}


def test_screen_from_a_photo_message_is_sent_as_text_not_edited():
    """A callback on the browse sheet (a photo) must not try to edit it as text."""
    import session

    query = N(message=N(photo=(N(file_id="x"),), message_id=7, chat=N(id=42)))
    query.edit_message_text = AsyncMock()
    bot = MagicMock()
    bot.delete_message = AsyncMock()
    bot.send_message = AsyncMock(return_value=N(message_id=9))
    ctx = N(bot=bot)

    mid = asyncio.run(session.render(ctx, query, 42, "Settings", None))

    query.edit_message_text.assert_not_called()
    bot.delete_message.assert_awaited_once_with(chat_id=42, message_id=7)
    bot.send_message.assert_awaited_once()
    assert mid == 9
