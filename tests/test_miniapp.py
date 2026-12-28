"""Mini App: sign-in check and the read-only API."""

import asyncio
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import urlencode

from test_handlers import FakeBot, make_store  # noqa: F401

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


def test_thumbnail_without_a_picture_is_404(bot_env):
    headers = {"X-Init-Data": signed_init_data()}

    async def scenario(client):
        resp = await client.get("/api/thumb/1", headers=headers)
        return resp.status, resp.content_type, await resp.read()

    status, ctype, body = _run(bot_env, scenario)
    assert status == 404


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


def test_folder_paging_returns_pages_and_more_flag(bot_env):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    store = make_store(bot_env)
    for i in range(70):
        store.add_file({"message_id": 1000 + i, "filename": f"bulk{i}.txt", "folder": "Root/Bulk",
                        "type": "document", "stored_at": f"2026-12-01T10:{i % 60:02d}:00+05:30"})
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            first = await (await client.get("/api/folder?path=Root/Bulk&limit=60", headers=SIGNED)).json()
            second = await (await client.get("/api/folder?path=Root/Bulk&offset=60&limit=60", headers=SIGNED)).json()
            return first, second

    first, second = asyncio.run(go())
    assert len(first["files"]) == 60 and first["has_more"] is True and first["total"] == 70
    assert len(second["files"]) == 10 and second["has_more"] is False


def test_type_filter_limits_files_and_bad_values_fall_back(bot_env):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    store = make_store(bot_env)
    store.add_file({"message_id": 2000, "filename": "cat.jpg", "folder": "Root", "type": "photo"})
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            photos = await (await client.get("/api/folder?path=Root&type=photo", headers=SIGNED)).json()
            bogus = await (await client.get("/api/folder?path=Root&type=drop;table&limit=abc", headers=SIGNED)).json()
            return photos, bogus

    photos, bogus = asyncio.run(go())
    assert [f["name"] for f in photos["files"]] == ["cat.jpg"]
    assert bogus["total"] == 2  # unknown filter means all; bad limit uses the default


def _session(bot_env, scenario):
    """Run a scenario against one app and one store, so changes carry over between requests."""
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    store = make_store(bot_env)
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            return await scenario(client)

    return asyncio.run(go())


async def _json_post(client, path, payload):
    resp = await client.post(path, json=payload, headers=SIGNED)
    return resp.status, await resp.json()


def test_rename_keeps_the_extension_and_refuses_slashes(bot_env):
    async def scenario(client):
        ok = await _json_post(client, "/api/rename", {"id": 1, "name": "Quarterly"})
        bad = await _json_post(client, "/api/rename", {"id": 1, "name": "a/b"})
        gone = await _json_post(client, "/api/rename", {"id": 999, "name": "x"})
        return ok, bad, gone

    (ok_s, ok), (bad_s, _), (gone_s, _) = _session(bot_env, scenario)
    assert ok_s == 200 and ok["name"] == "Quarterly.pdf"
    assert bad_s == 400 and gone_s == 404


def test_tags_favourite_and_note_are_saved(bot_env):
    async def scenario(client):
        tags = await _json_post(client, "/api/tags", {"id": 1, "tags": ["#Tax", "tax", "2026"]})
        bad_tags = await _json_post(client, "/api/tags", {"id": 1, "tags": ["a,b"]})
        fav = await _json_post(client, "/api/favourite", {"id": 1, "on": True})
        note = await _json_post(client, "/api/note", {"id": 1, "note": "  keep this  "})
        details = await (await client.get("/api/file/1", headers=SIGNED)).json()
        return tags, bad_tags[0], fav, note, details

    tags, bad, fav, note, details = _session(bot_env, scenario)
    assert tags[1]["tags"] == ["2026", "tax"]
    assert bad == 400 and fav[1]["favourite"] is True and note[1]["note"] == "keep this"
    assert details["favourite"] is True and details["note"] == "keep this"


def test_preview_or_player_open_is_recorded_as_recent(bot_env):
    async def scenario(client):
        missing = await _json_post(client, "/api/opened", {"id": 999999})
        bad = await _json_post(client, "/api/opened", {"id": "1"})
        ok = await _json_post(client, "/api/opened", {"id": 1})
        activity = await (await client.get("/api/activity", headers=SIGNED)).json()
        return missing[0], bad[0], ok[0], activity

    missing, bad, ok, activity = _session(bot_env, scenario)
    assert missing == 404 and bad == 404 and ok == 200
    assert any(f["id"] == 1 for f in activity["opened"])


def test_folder_create_rename_and_trash(bot_env):
    async def scenario(client):
        created = await _json_post(client, "/api/folder/create", {"parent": "Root", "name": "Taxes"})
        again = await _json_post(client, "/api/folder/create", {"parent": "Root", "name": "Taxes"})
        renamed = await _json_post(client, "/api/folder/rename", {"path": "Root/Work", "name": "Office"})
        root = await _json_post(client, "/api/folder/rename", {"path": "Root", "name": "X"})
        trashed = await _json_post(client, "/api/folder/trash", {"path": "Root/Office"})
        root_trash = await _json_post(client, "/api/folder/trash", {"path": "Root"})
        return created, again[0], renamed, root[0], trashed, root_trash[0]

    created, again, renamed, root, trashed, root_trash = _session(bot_env, scenario)
    assert created[1]["path"] == "Root/Taxes" and again == 409
    assert renamed[1]["path"] == "Root/Office" and root == 404
    assert trashed[1]["trashed"] == 2 and root_trash == 404


def test_trash_can_be_listed_and_restored(bot_env):
    async def scenario(client):
        await _json_post(client, "/api/trash", {"ids": [1]})
        listing = await (await client.get("/api/trash", headers=SIGNED)).json()
        restored = await _json_post(client, "/api/restore", {"ids": [1]})
        after = await (await client.get("/api/folder?path=Root", headers=SIGNED)).json()
        return listing, restored, after

    listing, restored, after = _session(bot_env, scenario)
    assert [f["id"] for f in listing["files"]] == [1]
    assert restored[1]["restored"] == 1
    assert [f["id"] for f in after["files"]] == [1]


def test_share_links_are_listed_and_revoked(bot_env):
    async def scenario(client):
        await client.get("/api/open/1", headers=SIGNED)
        listed = await (await client.get("/api/shares", headers=SIGNED)).json()
        revoked = await _json_post(client, "/api/shares/revoke", {"kind": "file", "id": 1})
        after = await (await client.get("/api/shares", headers=SIGNED)).json()
        return listed, revoked[0], after

    listed, revoked, after = _session(bot_env, scenario)
    assert [f["id"] for f in listed["files"]] == [1]
    assert revoked == 200 and after["files"] == []


class MediaBot(FakeBot):
    """A fake bot whose files can be downloaded, as the real Bot API allows for small files."""

    def __init__(self, payloads):
        super().__init__()
        self.payloads = payloads

    async def get_file(self, file_id):
        payload = self.payloads[file_id]

        class _File:
            file_size = len(payload)

            async def download_as_bytearray(self):
                return bytearray(payload)

        return _File()


def _media_session(bot_env, payloads, scenario):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    store = make_store(bot_env)
    store.add_file({"message_id": 3001, "filename": "cat.jpg", "folder": "Root", "type": "photo",
                    "file_size": 9, "send_file_id": "photo-id", "send_kind": "photo"})
    store.add_file({"message_id": 3002, "filename": "clip.mp4", "folder": "Root", "type": "video",
                    "file_size": 10, "send_file_id": "video-id", "send_kind": "video"})
    store.add_file({"message_id": 3003, "filename": "huge.mp4", "folder": "Root", "type": "video",
                    "file_size": 500 * 1024 * 1024, "send_file_id": "huge-id", "send_kind": "video"})
    app = miniapp.build_web_app(MediaBot(payloads), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            return await scenario(client)

    return asyncio.run(go())


def test_photo_preview_returns_the_image(bot_env):
    async def scenario(client):
        resp = await client.get("/api/preview/1", headers=SIGNED)
        return resp.status, resp.content_type, await resp.read()

    # Id 1 is a.pdf from the seeded store, which has no send ID, so it has no preview.
    status, _, _ = _media_session(bot_env, {}, scenario)
    assert status == 404

    async def photo(client):
        resp = await client.get("/api/preview/3001", headers=SIGNED)
        return resp.status, resp.content_type, await resp.read()

    status, ctype, body = _media_session(bot_env, {"photo-id": b"\xff\xd8jpegdata"}, photo)
    assert status == 200 and ctype == "image/jpeg" and body == b"\xff\xd8jpegdata"


def test_grants_are_one_time_bound_and_cancellable(bot_env, monkeypatch, tmp_path):
    from web import grants as module

    clock = [1000.0]
    monkeypatch.setattr(module.time, "time", lambda: clock[0])
    grants = module.Grants(tmp_path / "g.db")
    code = grants.new_code(7)
    assert grants.redeem(8, code, "A") is None
    token = grants.redeem(7, code, "A")
    assert token and grants.redeem(7, code, "A") is None
    assert grants.check(7, "download", token, "A")
    assert module.Grants(tmp_path / "g.db").check(7, "download", token, "A")  # survives a restart
    assert token.encode() not in (tmp_path / "g.db").read_bytes()  # only its hash is stored
    assert not grants.check(7, "download", token, "B")
    assert not grants.check(7, "view", token, "A")
    clock[0] += module.DOWNLOAD_TTL + 1
    assert not grants.check(7, "download", token, "A")
    late = grants.new_code(7)
    clock[0] += module.CODE_TTL + 1
    assert grants.redeem(7, late, "A") is None
    view, unused = grants.view(7), grants.new_code(7)
    grants.cancel_all()
    assert not grants.check(7, "view", view)
    assert grants.redeem(7, unused, "A") is None


def test_download_link_works_once_alerts_and_can_be_cancelled(bot_env):
    from unittest.mock import AsyncMock

    sent = AsyncMock()

    async def scenario(client):
        async def link():
            issued = await client.post("/api/stream-token", json={"id": 3002, "download": True}, headers=SIGNED)
            return (await issued.json())["url"]

        url, me = await link(), {"User-Agent": "Mine"}
        preview = await client.get(url, headers={"User-Agent": "TelegramBot"}, allow_redirects=False)
        head = await client.head(url, headers=me)
        first = await client.get(url, headers=me, allow_redirects=False)
        again = await client.get(url, headers=me, allow_redirects=False)
        cookie = f"sd_dl_3002={first.cookies['sd_dl_3002'].value}"
        clean = first.headers["Location"]
        mine = await client.get(clean, headers={**me, "Cookie": cookie})
        body = await mine.read()
        other = await client.get(clean, headers={"User-Agent": "Other", "Cookie": cookie})
        pending = await link()
        await client.post("/api/downloads/cancel", json={}, headers=SIGNED)
        after = await client.get(clean, headers={**me, "Cookie": cookie})
        unopened = await client.get(pending, headers=me, allow_redirects=False)
        unsigned = await client.post("/api/downloads/cancel", json={})
        return (preview.status, head.status, first.status, again.status, clean, mine.status, body,
                other.status, after.status, unopened.status, unsigned.status)

    original = MediaBot.__init__

    def with_alerts(self, *args):
        original(self, *args)
        self.send_message = sent

    MediaBot.__init__ = with_alerts
    try:
        got = _media_session(bot_env, {"video-id": b"0123456789"}, scenario)
    finally:
        MediaBot.__init__ = original
    assert got == (403, 405, 303, 403, "/download/3002", 200, b"0123456789", 403, 403, 403, 401)
    sent.assert_awaited_once()
    assert sent.await_args.kwargs["chat_id"] == 42


def test_cancelling_cuts_off_a_running_transfer(bot_env, monkeypatch):
    from aiohttp import ClientPayloadError
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp
    import mtproto

    async def size_of(mid):
        return 200

    async def iter_bytes(mid, start, end):
        yield b"x" * 100
        await asyncio.sleep(30)  # the rest never arrives unless the test fails
        yield b"y" * 100

    monkeypatch.setattr(mtproto, "enabled", lambda: True)
    monkeypatch.setattr(mtproto, "size_of", size_of)
    monkeypatch.setattr(mtproto, "iter_bytes", iter_bytes)
    store = make_store(bot_env)
    store.add_file({"message_id": 7, "filename": "long.mp4", "folder": "Root", "type": "video",
                    "file_size": 500 * 1024 * 1024, "send_file_id": "x", "send_kind": "video"})
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            issued = await client.post("/api/stream-token", json={"id": 7}, headers=SIGNED)
            cookie = f"sd_play_7={issued.cookies['sd_play_7'].value}"
            running = await client.get("/stream/7", headers={"Cookie": cookie})
            first = await running.content.readexactly(100)
            await client.post("/api/downloads/cancel", json={}, headers=SIGNED)
            try:
                await asyncio.wait_for(running.read(), 5)
            except ClientPayloadError:
                return first, True
            return first, False

    assert asyncio.run(go()) == (b"x" * 100, True)


def test_range_headers_are_parsed_and_checked():
    import miniapp

    assert miniapp.parse_range(None, 10) is None
    assert miniapp.parse_range("bytes=2-5", 10) == (2, 5)
    assert miniapp.parse_range("bytes=4-", 10) == (4, 9)
    assert miniapp.parse_range("bytes=-3", 10) == (7, 9)
    for bad in ("bytes=20-30", "bytes=5-2", "items=1-2", "bytes=0-1,4-5"):
        try:
            miniapp.parse_range(bad, 10)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_video_plays_in_ranges_with_a_valid_token(bot_env):
    async def scenario(client):
        issued = await client.post("/api/stream-token", json={"id": 3002}, headers=SIGNED)
        url = (await issued.json())["url"]
        cookie = f"sd_play_3002={issued.cookies['sd_play_3002'].value}"
        full = await client.get(url, headers={"Cookie": cookie})
        part = await client.get(url, headers={"Cookie": cookie, "Range": "bytes=2-4"})
        forged = await client.get("/stream/3002", headers={"Range": "bytes=0-1",
                                                           "Cookie": "sd_play_3002=9999999999.00"})
        return url, full.status, await full.read(), part.status, part.headers["Content-Range"], await part.read(), forged.status

    url, full_s, full_b, part_s, crange, part_b, forged_s = _media_session(
        bot_env, {"video-id": b"0123456789"}, scenario)
    assert url == "/stream/3002"  # the token is in a cookie, never in the URL
    assert full_s == 200 and full_b == b"0123456789"
    assert part_s == 206 and crange == "bytes 2-4/10" and part_b == b"234"
    assert forged_s == 403


def test_videos_too_large_for_the_bot_say_so_without_mtproto(bot_env, monkeypatch):
    import mtproto

    monkeypatch.setattr(mtproto, "enabled", lambda: False)

    async def scenario(client):
        issued = await client.post("/api/stream-token", json={"id": 3003}, headers=SIGNED)
        url = (await issued.json())["url"]
        cookie = f"sd_play_3003={issued.cookies['sd_play_3003'].value}"
        resp = await client.get(url, headers={"Cookie": cookie})
        return resp.status, (await resp.json())["error"]

    status, message = _media_session(bot_env, {}, scenario)
    assert status == 413 and "too large" in message


def test_timeline_lists_periods_and_their_files(bot_env):
    async def scenario(client):
        overview = await (await client.get("/api/timeline", headers=SIGNED)).json()
        months = await (await client.get("/api/timeline/files?key=m:2026-12", headers=SIGNED)).json()
        bogus = await client.get("/api/timeline/files?key=x", headers=SIGNED)
        return overview, months, bogus.status

    overview, months, bogus = _session(bot_env, scenario)
    assert [q["key"] for q in overview["quick"]] == ["t", "w"]
    assert any(m["key"] == "m:2026-12" and m["count"] == 3 for m in overview["months"])
    assert months["title"] == "December 2026" and months["total"] == 3
    assert bogus == 404


def test_storage_reports_sizes_by_folder_and_type(bot_env):
    async def scenario(client):
        return await (await client.get("/api/storage?path=Root", headers=SIGNED)).json()

    data = _session(bot_env, scenario)
    assert data["count"] == 3 and data["size"] == 10 + 20 + 5  # sizes from make_store
    assert data["folders"][0]["name"] == "Work" and data["folders"][0]["count"] == 2
    assert {t["type"] for t in data["types"]} >= {"document", "video"}


def test_rate_limiter_allows_a_window_then_refuses():
    import miniapp

    limiter = miniapp.RateLimiter(3, window=60)
    assert [limiter.allow(now=0), limiter.allow(now=1), limiter.allow(now=2)] == [True, True, True]
    assert limiter.allow(now=3) is False
    assert limiter.allow(now=62) is True  # the first call has left the window


def test_too_many_changes_get_429(bot_env):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    store = make_store(bot_env)
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42,
                                write_per_minute=2)

    async def go():
        async with TestClient(TestServer(app)) as client:
            codes = []
            for _ in range(3):
                resp = await client.post("/api/note", json={"id": 1, "note": "x"}, headers=SIGNED)
                codes.append(resp.status)
            return codes

    assert asyncio.run(go()) == [200, 200, 429]


def test_upload_and_share_check_their_input(bot_env):
    from aiohttp import FormData

    async def scenario(client):
        head = {"X-Init-Data": signed_init_data()}
        form = FormData()
        form.add_field("file", b"", filename="a.txt")
        empty = await client.post("/api/upload", data=form, headers=head)
        anon = await client.post("/api/upload", data=b"x")
        hours = await client.post("/api/share", json={"id": 1, "hours": 5}, headers=head)
        return empty.status, anon.status, hours.status

    assert _run(bot_env, scenario) == (400, 401, 400)


def test_upload_stores_the_file_once(bot_env):
    from types import SimpleNamespace as NS

    from aiohttp import FormData
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    deleted = []

    class Bot:
        async def send_document(self, **kw):
            doc = NS(file_id="f", file_unique_id="brand-new", thumbnail=None)
            return NS(message_id=900 + len(deleted), document=doc, photo=None, video=None,
                      audio=None, voice=None, sticker=None, animation=None, video_note=None)

        async def delete_message(self, **kw):
            deleted.append(kw["message_id"])

    store = make_store(bot_env)
    app = miniapp.build_web_app(Bot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            out = []
            for _ in range(2):
                form = FormData()
                form.add_field("file", b"hello", filename="a.txt")
                res = await client.post("/api/upload", data=form,
                                        headers={"X-Init-Data": signed_init_data()})
                out.append(res.status)
            return out

    assert asyncio.run(go()) == [200, 409]
    assert store.get_file(900)["filename"] == "a.txt" and len(deleted) == 1


def test_tab_data_and_bulk_checks(bot_env):
    async def scenario(client):
        head = {"X-Init-Data": signed_init_data()}
        out = [(await client.get(f"/api/{n}", headers=head)).status
               for n in ("home", "recent", "saved", "duplicates")]
        bad = await client.post("/api/bulk", json={"ids": [999999], "action": "copy"}, headers=head)
        return out, bad.status >= 400

    assert _run(bot_env, scenario) == ([200] * 4, True)


def test_smallest_sort_is_accepted(bot_env):
    async def scenario(client):
        res = await client.get("/api/folder?path=Root&sort=smallest",
                               headers={"X-Init-Data": signed_init_data()})
        sizes = [f["size"] for f in (await res.json())["files"] if f["size"] is not None]
        return res.status, sizes == sorted(sizes)

    assert _run(bot_env, scenario) == (200, True)


def test_bulk_rename_keeps_extensions(bot_env):
    from aiohttp.test_utils import TestClient, TestServer

    import miniapp

    store = make_store(bot_env)
    for mid, name in ((801, "a.jpg"), (802, "b.png")):
        store.add_file({"message_id": mid, "filename": name, "folder": "Root", "type": "photo"})
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            await client.post("/api/bulk", json={"ids": [801, 802], "action": "rename", "name": "trip"},
                              headers={"X-Init-Data": signed_init_data()})

    asyncio.run(go())
    assert [store.get_file(i)["filename"] for i in (801, 802)] == ["trip 1.jpg", "trip 2.png"]


def test_new_routes_need_sign_in_and_validate(bot_env):
    async def scenario(client):
        head = {"X-Init-Data": signed_init_data()}
        anon = await client.get("/api/largest-folders")
        ok = await client.get("/api/largest-folders", headers=head)
        recent = await client.get("/api/recent?limit=abc", headers=head)
        bad = await client.post("/api/type", json={"id": True, "type": "photo"}, headers=head)
        return anon.status, ok.status, recent.status, bad.status

    assert _run(bot_env, scenario) == (401, 200, 200, 404)


def test_download_is_safe_and_activity_is_private(bot_env):
    async def scenario(client):
        head = {"X-Init-Data": signed_init_data()}
        anon = await client.get("/api/activity")
        forged = await client.get("/stream/1?dl=1")
        ok = await client.get("/api/activity", headers=head)
        return anon.status, forged.status, ok.status

    assert _run(bot_env, scenario) == (401, 403, 200)


def test_revoked_links_are_listed(bot_env):
    store = make_store(bot_env)
    store.add_file({"message_id": 811, "filename": "s.pdf", "folder": "Root", "type": "document"})
    store.create_share(811, 1)
    store.revoke_share_token(811)
    store.record_open(811)
    assert store.ended_shares()[0]["label"] == "s.pdf"
    assert store.recently_opened()[0]["message_id"] == 811


def test_expired_links_are_listed_and_copies_get_no_link(bot_env):
    store = make_store(bot_env)
    store.add_file({"message_id": 821, "filename": "old.txt", "folder": "Root", "type": "document"})
    store.create_share(821, -1)
    assert [s["label"] for s in store.expired_shares()] == ["old.txt"]
    assert all(r["message_id"] != 821 for r in store.active_file_shares())


def test_folder_move(bot_env):
    async def scenario(client):
        await _json_post(client, "/api/folder/create", {"parent": "Root", "name": "Archive"})
        move = "/api/folder/move"
        inside = await _json_post(client, move, {"path": "Root/Work", "dest": "Root/Work"})
        gone = await _json_post(client, move, {"path": "Root/Work", "dest": "Root/Nope"})
        ok = await _json_post(client, move, {"path": "Root/Work", "dest": "Root/Archive"})
        same = await _json_post(client, move, {"path": "Root/Archive/Work", "dest": "Root/Archive"})
        await _json_post(client, "/api/folder/create", {"parent": "Root", "name": "Work"})
        clash = await _json_post(client, move, {"path": "Root/Work", "dest": "Root/Archive"})
        trashed = await _json_post(client, "/api/folder/trash", {"path": "Root/Archive/Work"})
        unsigned = await client.post(move, json={"path": "Root/Archive", "dest": "Root/Work"})
        return inside[0], gone[0], ok, same[0], clash[0], trashed, unsigned.status

    inside, gone, ok, same, clash, trashed, unsigned = _session(bot_env, scenario)
    assert inside == 409 and gone == 404 and same == 409 and clash == 409
    assert ok[1]["path"] == "Root/Archive/Work"
    assert trashed[1]["trashed"] == 2  # both files moved with the folder
    assert unsigned in (401, 403)


def test_folder_copy(bot_env):
    async def scenario(client):
        await _json_post(client, "/api/folder/create", {"parent": "Root", "name": "Backup"})
        url = "/api/folder/copy"
        into_self = await _json_post(client, url, {"path": "Root/Work", "dest": "Root/Work"})
        ok = await _json_post(client, url, {"path": "Root/Work", "dest": "Root/Backup"})
        again = await _json_post(client, url, {"path": "Root/Work", "dest": "Root/Backup"})
        old = await _json_post(client, "/api/folder/trash", {"path": "Root/Work"})
        new = await _json_post(client, "/api/folder/trash", {"path": "Root/Backup/Work"})
        return into_self[0], ok, again[0], old, new

    into_self, ok, again, old, new = _session(bot_env, scenario)
    assert into_self == 409 and again == 409
    assert ok[1] == {"path": "Root/Backup/Work", "copied": 2}
    assert old[1]["trashed"] == 2 and new[1]["trashed"] == 2  # originals kept, copies recorded


def test_search_filters_and_folders(bot_env):
    async def scenario(client):
        await _json_post(client, "/api/note", {"id": 1, "note": "zebra"})
        await _json_post(client, "/api/favourite", {"id": 1, "on": True})

        async def find(query):
            return await (await client.get("/api/search?" + query, headers=SIGNED)).json()

        return [await find(q) for q in ("q=zebra", "fav=1", "q=zebra&folder=Root/Nope",
                                        "q=work", "q=zebra&min=1000000000", "q=")]

    note, fav, elsewhere, folder, big, empty = _session(bot_env, scenario)
    assert note["total"] == 1 and fav["total"] == 1 and elsewhere["total"] == 0
    assert "Root/Work" in [f["path"] for f in folder["folders"]]
    assert big["total"] == 0 and empty["total"] == 0


def test_shares_return_links_until_revoked(bot_env):
    async def scenario(client):
        made = await _json_post(client, "/api/share", {"id": 1, "hours": 24})
        folder = await _json_post(client, "/api/share", {"path": "Root/Work", "hours": 1, "once": True})
        live = await (await client.get("/api/shares", headers=SIGNED)).json()
        await _json_post(client, "/api/shares/revoke", {"kind": "file", "id": 1})
        after = await (await client.get("/api/shares", headers=SIGNED)).json()
        unsigned = await client.get("/api/shares")
        return made, folder, live, after, unsigned.status

    made, folder, live, after, unsigned = _session(bot_env, scenario)
    assert live["files"][0]["url"] == made[1]["url"]
    assert live["folders"][0]["url"] == folder[1]["url"] and "token" not in live["folders"][0]
    assert after["files"] == [] and unsigned in (401, 403)


def test_trashed_file_can_be_deleted_for_good(bot_env):
    async def scenario(client):
        live = await _json_post(client, "/api/trash/delete", {"ids": [1]})
        await _json_post(client, "/api/trash", {"ids": [1]})
        gone = await _json_post(client, "/api/trash/delete", {"ids": [1]})
        listing = await (await client.get("/api/trash", headers=SIGNED)).json()
        by_type = await client.get("/api/folder?path=Root&sort=type", headers=SIGNED)
        return live[0], gone, listing, by_type.status

    live, gone, listing, status = _session(bot_env, scenario)
    assert live == 409 and gone[1]["deleted"] == 1
    assert listing["files"] == [] and status == 200


def test_sort_by_last_change_and_duplicate_search(bot_env):
    async def scenario(client):
        await _json_post(client, "/api/note", {"id": 1, "note": "edited"})
        listing = await (await client.get("/api/folder?path=Root&sort=modified", headers=SIGNED)).json()
        dups = await client.get("/api/search?dup=1", headers=SIGNED)
        script = await client.get("/pdf.min.mjs")
        return listing, dups.status, script.status

    listing, dups, script = _session(bot_env, scenario)
    assert listing["files"][0]["id"] == 1 and dups == 200 and script == 200


def test_bundled_inter_font_is_served_to_the_page(bot_env):
    async def scenario(client):
        resp = await client.get("/fonts/inter-400.woff2")
        body = await resp.read()
        return resp.status, resp.headers.get("Content-Type", ""), body[:4]

    status, ctype, magic = _run(bot_env, scenario)
    assert status == 200
    assert ctype.startswith("font/woff2")
    assert magic == b"wOF2"


def test_size_history_returns_daily_totals(bot_env):
    import miniapp

    store = make_store(bot_env)
    store.record_size_snapshot(1234, 5)
    app = miniapp.build_web_app(FakeBot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)
    from aiohttp.test_utils import TestClient, TestServer

    async def go():
        async with TestClient(TestServer(app)) as client:
            resp = await client.get("/api/size-history?days=30", headers={"X-Init-Data": signed_init_data()})
            return resp.status, await resp.json()

    status, body = asyncio.run(go())
    assert status == 200
    assert [d["bytes"] for d in body["days"]] == [1234]


def test_manual_backup_sends_a_snapshot_to_the_owner(bot_env):
    import miniapp
    from aiohttp.test_utils import TestClient, TestServer

    sent = []

    class Bot(FakeBot):
        async def send_document(self, chat_id, document, filename, caption, **kw):
            sent.append((filename, caption))
            return self._msg()

    store = make_store(bot_env)
    app = miniapp.build_web_app(Bot(), store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            resp = await client.post("/api/backup", json={}, headers={"X-Init-Data": signed_init_data()})
            return resp.status, await resp.json()

    status, body = asyncio.run(go())
    assert status == 200 and body["ok"] is True
    assert len(sent) == 1
    assert sent[0][0]
    assert "Manual" in sent[0][1]


def test_new_folder_keeps_its_colour_and_icon(bot_env):
    headers = {"X-Init-Data": signed_init_data()}

    async def scenario(client):
        made = await client.post("/api/folder/create", json={"parent": "Root", "name": "Trips", "color": "green", "icon": "star"}, headers=headers)
        listing = await (await client.get("/api/folder?path=Root", headers=headers)).json()
        refused = await client.post("/api/folder/create", json={"parent": "Root", "name": "Bad", "color": "pink", "icon": "x"}, headers=headers)
        return made.status, listing["folders"], refused.status, await client.get("/api/folder?path=Root", headers=headers)

    made, folders, refused_status, _ = _run(bot_env, scenario)
    assert made == 200
    trips = [f for f in folders if f["name"] == "Trips"]
    assert trips and trips[0]["color"] == "green" and trips[0]["icon"] == "star"
    assert refused_status == 200  # an unknown colour is ignored: the folder is still created, without a style


class _UploadBot:
    """Stores each sent file under a fixed unique id, so a second send counts as a duplicate."""

    def __init__(self, unique="same", fail=False):
        self.unique, self.fail, self.deleted = unique, fail, []
        self._next = 700

    async def send_document(self, **kw):
        from telegram.error import TelegramError

        if self.fail:
            raise TelegramError("nope")
        self._next += 1
        doc = SimpleNamespace(file_id=f"f{self._next}", file_unique_id=self.unique, thumbnail=None)
        return SimpleNamespace(message_id=self._next, document=doc, photo=None, video=None,
                               audio=None, voice=None, sticker=None, animation=None, video_note=None)

    async def delete_message(self, **kw):
        self.deleted.append(kw["message_id"])


def _resumable_client(bot_env, bot, monkeypatch):
    import miniapp
    import web.common

    monkeypatch.setattr(web.common, "SESSIONS_DIR", bot_env / "sessions")
    store = make_store(bot_env)
    app = miniapp.build_web_app(bot, store, "storm_bot", bot_token=TOKEN, owner_id=42)
    return store, app


def test_resumable_upload_pauses_resumes_and_stores(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    bot = _UploadBot()
    store, app = _resumable_client(bot_env, bot, monkeypatch)
    raw = {"Content-Type": "application/octet-stream", "X-Init-Data": signed_init_data()}
    head = {"X-Init-Data": signed_init_data()}

    async def go():
        async with TestClient(TestServer(app)) as client:
            started = await client.post("/api/upload/start", json={"name": "big.bin", "size": 10, "folder": "Root"},
                                        headers={**head, "Content-Type": "application/json"})
            sid = (await started.json())["id"]
            first = await client.post(f"/api/upload/{sid}/chunk?offset=0", data=b"012345", headers=raw)
            wrong = await client.post(f"/api/upload/{sid}/chunk?offset=0", data=b"zz", headers=raw)
            early = await client.post(f"/api/upload/{sid}/finish", json={}, headers={**head, "Content-Type": "application/json"})
            status = await client.get(f"/api/upload/{sid}", headers=head)
            second = await client.post(f"/api/upload/{sid}/chunk?offset=6", data=b"6789", headers=raw)
            too_far = await client.post(f"/api/upload/{sid}/chunk?offset=10", data=b"x", headers=raw)
            done = await client.post(f"/api/upload/{sid}/finish", json={}, headers={**head, "Content-Type": "application/json"})
            gone = await client.get(f"/api/upload/{sid}", headers=head)
            log = await client.get("/api/upload-log", headers=head)
            return (started.status, first.status, wrong.status, (await wrong.json())["received"],
                    early.status, status.status, (await status.json())["received"], second.status,
                    too_far.status, done.status, gone.status, (await log.json())["uploads"][0]["status"])

    assert asyncio.run(go()) == (200, 200, 409, 6, 409, 200, 6, 200, 400, 200, 404, "stored")
    assert store.get_file(701)["filename"] == "big.bin"


def test_duplicate_keeps_the_session_so_it_can_be_forced(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    bot = _UploadBot(unique="same")
    store, app = _resumable_client(bot_env, bot, monkeypatch)
    head = {"X-Init-Data": signed_init_data(), "Content-Type": "application/json"}
    raw = {"Content-Type": "application/octet-stream", "X-Init-Data": signed_init_data()}

    async def upload(client, name):
        sid = (await (await client.post("/api/upload/start", json={"name": name, "size": 3, "folder": "Root"},
                                        headers=head)).json())["id"]
        await client.post(f"/api/upload/{sid}/chunk?offset=0", data=b"abc", headers=raw)
        return sid, await client.post(f"/api/upload/{sid}/finish", json={}, headers=head)

    async def go():
        async with TestClient(TestServer(app)) as client:
            await upload(client, "first.txt")
            sid, dup = await upload(client, "second.txt")
            still = await client.get(f"/api/upload/{sid}", headers=head)
            forced = await client.post(f"/api/upload/{sid}/finish?force=1", json={}, headers=head)
            return dup.status, still.status, forced.status

    assert asyncio.run(go()) == (409, 200, 200)


def test_cancel_and_failures_are_recorded(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    bot = _UploadBot(fail=True)
    store, app = _resumable_client(bot_env, bot, monkeypatch)
    head = {"X-Init-Data": signed_init_data(), "Content-Type": "application/json"}
    raw = {"Content-Type": "application/octet-stream", "X-Init-Data": signed_init_data()}

    async def go():
        async with TestClient(TestServer(app)) as client:
            sid = (await (await client.post("/api/upload/start", json={"name": "x.txt", "size": 2, "folder": "Root"},
                                            headers=head)).json())["id"]
            await client.post(f"/api/upload/{sid}/chunk?offset=0", data=b"ok", headers=raw)
            failed = await client.post(f"/api/upload/{sid}/finish", json={}, headers=head)
            cancelled = await client.delete(f"/api/upload/{sid}", headers=head)
            after = await client.get(f"/api/upload/{sid}", headers=head)
            rows = (await (await client.get("/api/upload-log", headers=head)).json())["uploads"]
            return failed.status, cancelled.status, after.status, rows[0]["status"]

    assert asyncio.run(go()) == (502, 200, 404, "failed")


def test_chunks_are_capped_and_upload_routes_need_sign_in(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    bot = _UploadBot()
    _store, app = _resumable_client(bot_env, bot, monkeypatch)
    head = {"X-Init-Data": signed_init_data(), "Content-Type": "application/json"}
    raw = {"Content-Type": "application/octet-stream", "X-Init-Data": signed_init_data()}

    async def go():
        async with TestClient(TestServer(app)) as client:
            sid = (await (await client.post("/api/upload/start", json={"name": "y.bin", "size": 6 * 1024 * 1024,
                                                                     "folder": "Root"}, headers=head)).json())["id"]
            big = await client.post(f"/api/upload/{sid}/chunk?offset=0", data=b"0" * (4 * 1024 * 1024 + 1), headers=raw)
            anon = await client.post("/api/upload/start", json={"name": "z", "size": 1, "folder": "Root"},
                                     headers={"Content-Type": "application/json"})
            bad_id = await client.get("/api/upload/not-a-session", headers=head)
            return big.status, anon.status, bad_id.status

    assert asyncio.run(go()) == (413, 401, 404)


def test_upload_log_keeps_the_newest_rows(bot_env):
    store = make_store(bot_env)
    for i in range(505):
        store.log_upload(f"f{i}.txt", "Root", 1, "stored", None, i)
    rows = store.upload_log(600)
    assert len(rows) == 500 and rows[0]["name"] == "f504.txt" and rows[-1]["name"] == "f5.txt"


def test_timeline_files_honour_every_sort_order(bot_env):
    async def scenario(client):
        out = {}
        for sort in ("newest", "oldest", "alpha", "size"):
            res = await client.get(f"/api/timeline/files?key=m:2026-12&sort={sort}", headers=SIGNED)
            out[sort] = (await res.json())["files"]
        return out

    lists = _session(bot_env, scenario)
    names = [f["name"].lower() for f in lists["alpha"]]
    assert names == sorted(names)
    sizes = [f["size"] or 0 for f in lists["size"]]
    assert sizes == sorted(sizes, reverse=True)
    stamps = [f["stored_at"] for f in lists["oldest"]]
    assert stamps == sorted(stamps)


def test_only_the_owner_passes_the_me_check(bot_env):
    async def scenario(client):
        return (await client.get("/api/me", headers=SIGNED)).status, (await client.get("/api/me")).status

    assert _session(bot_env, scenario) == (200, 401)


def test_profile_photo_is_404_when_it_cannot_be_read(bot_env):
    async def scenario(client):
        return (await client.get("/api/me/photo", headers=SIGNED)).status

    assert _session(bot_env, scenario) == 404


def test_file_lists_carry_the_duration(bot_env):
    from web.common import _file_json

    rec = {"message_id": 1, "filename": "clip.mp4", "type": "video", "duration": 75}
    assert _file_json(rec)["duration"] == 75


def test_zip_download_works_once(bot_env):
    import io
    import zipfile

    async def scenario(client):
        issued = await client.post("/api/zip-token", json={"ids": [3002]}, headers=SIGNED)
        url = (await issued.json())["url"]
        first = await client.get(url, allow_redirects=False)
        key = first.headers["Location"].rsplit("/", 1)[1]
        cookie = f"sd_dl_{key}={first.cookies[f'sd_dl_{key}'].value}"
        packed = await client.get(first.headers["Location"], headers={"Cookie": cookie})
        body = await packed.read()
        again = await client.get(url, allow_redirects=False)
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            return [archive.read(n) for n in archive.namelist()], again.status

    assert _media_session(bot_env, {"video-id": b"0123456789"}, scenario) == ([b"0123456789"], 403)


def test_saved_rule_sorts_an_inbox_file(bot_env):
    from inbox_rules import route_inbox

    store = make_store(bot_env)
    store.set_inbox_rule("*cn*.pdf", "College/CN")
    assert route_inbox("CN notes.pdf", "document", store.inbox_rules()).endswith("College/CN")
