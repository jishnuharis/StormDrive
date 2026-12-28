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
