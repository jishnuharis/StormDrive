import asyncio
import io
import zipfile

from test_handlers import make_store
from test_miniapp import SIGNED, MediaBot, TOKEN


def test_zip_list_survives_a_restart(bot_env, tmp_path):
    from web.grants import Grants

    Grants(tmp_path / "g.db").save_zip(-1, [5, 6])
    Grants(tmp_path / "g.db").save_crc(5, 4294967295)
    again = Grants(tmp_path / "g.db")
    assert again.zip_ids(-1) == [5, 6] and again.crcs([5, 6]) == {5: 4294967295}


def test_split_upload_joins_downloads_and_zips(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp
    import mtproto
    import parts
    import services
    import web.uploads

    sent = {}

    pieces = {}

    async def save_part(file_id, index, _total, data, _big):
        pieces.setdefault(file_id, {})[index] = data

    async def send_parts(file_id, total, _name, _big):
        mid = 9000 + len(sent)
        sent[mid] = b"".join(pieces[file_id][i] for i in range(total))
        return mid

    async def iter_bytes(mid, start, end):
        yield sent[mid][start:end + 1]

    monkeypatch.setattr(mtproto, "enabled", lambda: True)
    monkeypatch.setattr(mtproto, "save_part", save_part)
    monkeypatch.setattr(mtproto, "send_parts", send_parts)
    monkeypatch.setattr(mtproto, "PIECE", 2)
    monkeypatch.setattr(web.uploads, "PART_BYTES", 6)
    monkeypatch.setattr(web.uploads, "MAX_UPLOAD", 4)
    monkeypatch.setattr(mtproto, "iter_bytes", iter_bytes)

    class Bot(MediaBot):
        async def delete_message(self, chat_id, message_id):
            sent.pop(message_id, None)

    store = make_store(bot_env)
    app = miniapp.build_web_app(Bot({}), store, "b", bot_token=TOKEN, owner_id=42)

    async def open_link(client, url):
        first = await client.get(url, allow_redirects=False)
        cookie = "; ".join(f"{k}={v.value}" for k, v in first.cookies.items())
        return await (await client.get(first.headers["Location"], headers={"Cookie": cookie})).read()

    async def go():
        async with TestClient(TestServer(app)) as client:
            async def post(url, **kw):
                return await (await client.post(url, headers=SIGNED, **kw)).json()

            sid = (await post("/api/upload/start",
                              json={"name": "big.bin", "size": 11, "folder": "Root"}))["id"]
            assert (await post(f"/api/upload/{sid}/chunk?offset=0", data=b"hello wo"))["received"] == 8
            status = await (await client.get(f"/api/upload/{sid}", headers=SIGNED)).json()
            assert status["received"] == 8  # what a reopened app resumes from
            await post(f"/api/upload/{sid}/chunk?offset=8", data=b"rld")
            reply = await post(f"/api/upload/{sid}/finish", json={})
            while reply.get("processing"):
                await asyncio.sleep(0.05)
                reply = await post(f"/api/upload/{sid}/finish", json={})
            ids = [reply["file"]["id"]]
            url = (await post("/api/stream-token", json={"id": ids[0], "download": True}))["url"]
            whole = await open_link(client, url)
            url = (await post("/api/zip-token", json={"ids": [ids[0]]}))["url"]
            archive = zipfile.ZipFile(io.BytesIO(await open_link(client, url)))
            assert archive.testzip() is None
            # A ZIP resumed from any byte must match the whole one, with or without cached CRCs.
            import zipstream

            entries = [("a", 5, "a"), ("b/c", 3, "b")]

            async def read_key(key):
                yield {"a": b"12345", "b": b"678"}[key]

            async def build(start, end, crcs):
                return b"".join([c async for c in zipstream.stream(entries, read_key, crcs, start, end)])

            size, cache = zipstream.total_size(entries), {}
            full = await build(0, size - 1, cache)
            assert len(full) == size and zipfile.ZipFile(io.BytesIO(full)).testzip() is None
            for at in range(size):
                assert await build(at, size - 1, {}) == full[at:]
                assert await build(at, size - 1, cache) == full[at:]
                assert await build(0, at, {}) == full[:at + 1]
            return ids[0], whole, archive.read("big.bin")

    mid, whole, zipped = asyncio.run(go())
    assert whole == zipped == b"hello world"
    assert len(store.get_parts(mid)) == 2

    async def read(start, end):
        return b"".join([c async for c in parts.iter_file(store, mid, start, end)])

    assert asyncio.run(read(4, 8)) == b"o wor"
    store.update_file(mid, deleted_at="2026-01-01T00:00:00")
    asyncio.run(services.delete_forever(Bot({}), 1, store, [mid]))
    assert not sent and not store.get_parts(mid)
