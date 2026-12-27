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
        "auth_date": str(int(time.time()) if auth_date is None else int(auth_date)),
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


def _post(bot_env, path, payload=None, headers=None, raw=None):
    async def scenario(client):
        kwargs = {"headers": headers}
        if raw is not None:
            kwargs["data"] = raw
        else:
            kwargs["json"] = payload
        resp = await client.post(path, **kwargs)
        return resp.status, await resp.json()

    return _run(bot_env, scenario)


SIGNED = {"X-Init-Data": signed_init_data()}


def test_static_page_and_script_have_security_headers(bot_env):
    async def scenario(client):
        page = await client.get("/")
        script = await client.get("/app.js")
        return page, script, await script.text()

    page, script, text = _run(bot_env, scenario)
    assert page.status == 200 and script.status == 200
    csp = page.headers["Content-Security-Policy"]
    assert "script-src 'self' https://telegram.org" in csp and "unsafe-inline" not in csp
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert "Access-Control-Allow-Origin" not in page.headers
    assert "use strict" in text


def test_sign_in_older_than_an_hour_is_refused():
    from miniapp import verify_init_data

    assert verify_init_data(signed_init_data(auth_date=time.time() - 30 * 60), TOKEN, owner_id=42)
    assert not verify_init_data(signed_init_data(auth_date=time.time() - 2 * 3600), TOKEN, owner_id=42)


def test_move_changes_the_folder_of_selected_files(bot_env):
    status, body = _post(bot_env, "/api/move", {"ids": [1], "dest": "Root/Work"}, SIGNED)
    assert status == 200 and body["moved"] == 1


def test_move_refuses_missing_folders_and_odd_paths(bot_env):
    status, _ = _post(bot_env, "/api/move", {"ids": [1], "dest": "Root/Nope"}, SIGNED)
    assert status == 404
    status, _ = _post(bot_env, "/api/move", {"ids": [1], "dest": "Root/../Work"}, SIGNED)
    assert status == 404


def test_trash_moves_files_out_of_the_listing(bot_env):
    async def scenario(client):
        resp = await client.post("/api/trash", json={"ids": [1, 3]}, headers=SIGNED)
        trashed = (resp.status, await resp.json())
        listing = await (await client.get("/api/folder?path=Root", headers=SIGNED)).json()
        return trashed, listing

    (status, body), listing = _run(bot_env, scenario)
    assert status == 200 and body["trashed"] == 2
    assert listing["files"] == []


def test_changes_need_sign_in_and_json(bot_env):
    assert _post(bot_env, "/api/trash", {"ids": [1]}, {})[0] == 401
    assert _post(bot_env, "/api/trash", raw="ids=1", headers=SIGNED)[0] == 415


def test_bad_batches_are_refused(bot_env):
    assert _post(bot_env, "/api/trash", {"ids": []}, SIGNED)[0] == 400
    assert _post(bot_env, "/api/trash", {"ids": ["1"]}, SIGNED)[0] == 400
    assert _post(bot_env, "/api/trash", {"ids": [True]}, SIGNED)[0] == 400
    assert _post(bot_env, "/api/trash", {"ids": list(range(1000, 1201))}, SIGNED)[0] == 400
    assert _post(bot_env, "/api/trash", {"ids": [999]}, SIGNED)[0] == 409
    assert _post(bot_env, "/api/trash", {"nope": 1}, SIGNED)[0] == 400


def test_hidden_panels_stay_hidden_in_the_stylesheet():
    from pathlib import Path

    css = (Path(__file__).resolve().parents[1] / "miniapp_style.css").read_text()
    assert "[hidden] { display: none !important; }" in css


class _MenuBot:
    def __init__(self):
        self.menus = []

    async def set_chat_menu_button(self, chat_id=None, menu_button=None):
        self.menus.append((chat_id, type(menu_button).__name__))


def test_menu_button_is_shown_only_to_the_owner(monkeypatch):
    import miniapp

    monkeypatch.setenv("PUBLIC_URL", "https://drive.example.up.railway.app")
    bot = _MenuBot()
    asyncio.run(miniapp.set_menu_button(bot, owner_id=42))
    assert bot.menus == [(None, "MenuButtonDefault"), (42, "MenuButtonWebApp")]


def test_no_menu_button_when_public_url_is_missing(monkeypatch):
    import miniapp

    monkeypatch.delenv("PUBLIC_URL", raising=False)
    bot = _MenuBot()
    asyncio.run(miniapp.set_menu_button(bot, owner_id=42))
    assert bot.menus == [(None, "MenuButtonDefault")]
