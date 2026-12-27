"""Mini App: sign-in check and the read-only API."""

import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from test_handlers import FakeBot, bot_env, make_store  # noqa: F401

TOKEN = "123456:TEST"


def signed_init_data(user_id=42, token=TOKEN, auth_date=None, extra=None):
    params = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AAH",
        "user": json.dumps({"id": user_id, "first_name": "Smoothie"}),
    }
    params.update(extra or {})
    check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(params)


def test_valid_owner_sign_in_is_accepted():
    from miniapp import verify_init_data

    assert verify_init_data(signed_init_data(), TOKEN, owner_id=42)


def test_sign_in_is_rejected_when_wrong():
    from miniapp import verify_init_data

    assert not verify_init_data("", TOKEN, owner_id=42)
    assert not verify_init_data(signed_init_data(), "999:OTHER", owner_id=42)  # wrong bot
    assert not verify_init_data(signed_init_data(user_id=7), TOKEN, owner_id=42)  # not the owner
    assert not verify_init_data(signed_init_data(auth_date=time.time() - 3 * 86400), TOKEN, owner_id=42)
    tampered = signed_init_data().replace("Smoothie", "Mallory")
    assert not verify_init_data(tampered, TOKEN, owner_id=42)


def _client(bot_env):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    store = make_store(bot_env)
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)
    return TestClient, TestServer, app


def _run(bot_env, scenario):
    TestClient, TestServer, app = _client(bot_env)

    async def go():
        async with TestClient(TestServer(app)) as client:
            return await scenario(client)

    return asyncio.run(go())


def test_api_refuses_requests_without_sign_in(bot_env):
    async def scenario(client):
        resp = await client.get("/api/folder?path=Root")
        return resp.status

    assert _run(bot_env, scenario) == 401


def test_folder_listing_shows_subfolders_and_files(bot_env):
    headers = {"X-Init-Data": signed_init_data()}

    async def scenario(client):
        resp = await client.get("/api/folder?path=Root", headers=headers)
        return resp.status, await resp.json()

    status, data = _run(bot_env, scenario)
    assert status == 200
    assert [f["name"] for f in data["folders"]] == ["Work"]
    assert data["folders"][0]["count"] == 2
    assert [f["name"] for f in data["files"]] == ["a.pdf"]


def test_search_finds_files_by_name(bot_env):
    headers = {"X-Init-Data": signed_init_data()}

    async def scenario(client):
        resp = await client.get("/api/search?q=notes", headers=headers)
        return await resp.json()

    data = _run(bot_env, scenario)
    assert [f["name"] for f in data["files"]] == ["notes.txt"]


def test_open_returns_a_bot_link_and_missing_files_404(bot_env):
    headers = {"X-Init-Data": signed_init_data()}

    async def scenario(client):
        ok = await client.get("/api/open/1", headers=headers)
        missing = await client.get("/api/open/999", headers=headers)
        return ok.status, await ok.json(), missing.status

    status, body, missing = _run(bot_env, scenario)
    assert status == 200 and body["url"].startswith("https://t.me/storm_bot?start=f_")
    assert missing == 404


def test_thumbnail_is_a_jpeg(bot_env):
    headers = {"X-Init-Data": signed_init_data()}

    async def scenario(client):
        resp = await client.get("/api/thumb/1", headers=headers)
        return resp.status, resp.content_type, await resp.read()

    status, ctype, body = _run(bot_env, scenario)
    assert status == 200 and ctype == "image/jpeg" and body[:2] == b"\xff\xd8"


def test_page_is_served_without_sign_in(bot_env):
    async def scenario(client):
        resp = await client.get("/")
        return resp.status, await resp.text()

    status, html = _run(bot_env, scenario)
    assert status == 200 and "telegram-web-app.js" in html
