import asyncio
import io
import zipfile

import pytest

from test_handlers import make_store  # noqa: F401
from test_miniapp import SIGNED, MediaBot, TOKEN


def test_folder_and_file_zip(bot_env):
    from aiohttp.test_utils import TestClient, TestServer
    import miniapp

    store = make_store(bot_env)
    for mid, folder in ((11, "Root/Docs/sub"), (12, "Root")):
        store.add_file({"message_id": mid, "filename": f"{mid}.txt", "folder": folder, "type": "document",
                        "file_size": 3, "send_file_id": f"f{mid}", "send_kind": "document"})
    app = miniapp.build_web_app(MediaBot({"f11": b"abc", "f12": b"xyz"}), store, "b", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            body = {"folders": ["Root/Docs"], "ids": [12]}
            url = (await (await client.post("/api/zip-token", json=body, headers=SIGNED)).json())["url"]
            first = await client.get(url, allow_redirects=False)
            cookie = "; ".join(f"{k}={v.value}" for k, v in first.cookies.items())
            resp = await client.get(first.headers["Location"], headers={"Cookie": cookie})
            return zipfile.ZipFile(io.BytesIO(await resp.read())).namelist()

    assert sorted(asyncio.run(go())) == ["12.txt", "Docs/sub/11.txt"]


def test_search_inside_documents(bot_env):
    import docindex

    store = make_store(bot_env)
    store.add_file({"message_id": 9, "filename": "n.txt", "folder": "Root", "type": "document",
                    "file_size": 5, "send_file_id": "t", "send_kind": "document"})
    asyncio.run(docindex.index_batch(MediaBot({"t": b"Deadlock notes"}), store))
    assert [r["message_id"] for r in store.search("deadlock")] == [9]
    assert [r["message_id"] for r in store.search("a.pdf")] == [1]


def test_link_password_and_opens(bot_env):
    import sharepass

    store = make_store(bot_env)
    token = store.create_share(1, 1)
    hashed = sharepass.hash_password("secret")
    store.set_link_password(token, hashed)
    assert sharepass.check_password("secret", hashed) and not sharepass.check_password("nope", hashed)
    store.count_open(token)
    assert store.link_info(token) == (hashed, 1)


def test_private_links_are_refused(bot_env, tmp_path):
    import fetchurl

    for link in ("http://127.0.0.1/x", "http://[::1]/x", "http://169.254.169.254/x", "http://localhost/x",
                 "http://2130706433/x", "file:///etc/passwd"):
        with pytest.raises(Exception):
            asyncio.run(fetchurl.download(link, tmp_path))


def _api(store, bot, scenario):
    from aiohttp.test_utils import TestClient, TestServer
    import miniapp

    app = miniapp.build_web_app(bot, store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            return await scenario(client)

    return asyncio.run(go())


def test_offline_copy_is_for_favourites_and_signed_in_owner(bot_env):
    store = make_store(bot_env)
    store.add_file({"message_id": 21, "filename": "pic", "extension": ".jpg", "folder": "Root", "type": "photo",
                    "file_size": 3, "send_file_id": "p", "send_kind": "photo"})

    async def scenario(client):
        unsigned = (await client.get("/api/offline/21")).status
        plain = (await client.get("/api/offline/21", headers=SIGNED)).status
        store.update_file(21, favourite=True)
        kept = await client.get("/api/offline/21", headers=SIGNED)
        return unsigned, plain, kept.status, await kept.read(), kept.headers["Content-Disposition"]

    unsigned, plain, status, body, how = _api(store, MediaBot({"p": b"abc"}), scenario)
    assert (unsigned, plain, status, body) == (401, 403, 200, b"abc")
    assert how.startswith("attachment") and how.endswith("pic.jpg")


def test_open_in_chat_does_not_ask_the_owner_for_a_link_password(bot_env):
    import sharepass
    from test_handlers import FakeBot

    store = make_store(bot_env)
    token = store.create_share(1, 1, once=True)
    store.set_link_password(token, sharepass.hash_password("secret"))
    bot = FakeBot()

    async def scenario(client):
        return await (await client.get("/api/open/1", headers=SIGNED)).json()

    assert _api(store, bot, scenario) == {"url": "https://t.me/storm_bot"}
    assert bot.calls[-1][:2] == ("copy_message", 42)
    assert store.find_by_share_token(token)  # the one-time link is still unused


def test_documents_without_an_extension_in_the_name_are_searched(bot_env):
    import docindex

    store = make_store(bot_env)
    store.add_file({"message_id": 9, "filename": "notes", "extension": ".txt", "folder": "Root",
                    "type": "document", "file_size": 5, "send_file_id": "t", "send_kind": "document"})
    asyncio.run(docindex.index_batch(MediaBot({"t": b"Banker algorithm"}), store))
    assert [r["message_id"] for r in store.search("banker")] == [9]


def test_saved_names_are_safe():
    import fetchurl

    assert fetchurl.safe_name("../../.env\n") == "env"
    assert len(fetchurl.safe_name("é" * 300 + ".pdf").encode()) <= 200
    assert fetchurl.safe_name("...") == "download"


def test_every_served_file_is_copied_into_the_image():
    from pathlib import Path
    from web.common import STATIC

    root = Path(__file__).resolve().parent.parent
    docker = (root / "Dockerfile").read_text()
    for name, _type in STATIC.values():
        assert (root / name).exists()
        assert name.split("/")[0] in docker, f"{name} is missing from the Dockerfile"
