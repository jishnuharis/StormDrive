"""Save from a link: one code path for /save in the chat and the Mini App, with the same rules."""

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from test_handlers import make_store
from test_miniapp import TOKEN, signed_init_data  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


class LinkBot:
    """Stands in for the Telegram bot: records sends and deletes, and hands out unique IDs."""

    def __init__(self, unique_ids=None):
        self.deleted = []
        self.sent = []
        self._next = 900
        self._unique = list(unique_ids or [])

    async def send_document(self, chat_id, document=None, filename=None, **kw):
        self._next += 1
        self.sent.append(filename)
        unique = self._unique.pop(0) if self._unique else f"uniq-{self._next}"
        doc = NS(file_id=f"fid-{self._next}", file_unique_id=unique, thumbnail=None)
        return NS(message_id=self._next, document=doc, photo=None, video=None, audio=None,
                  voice=None, sticker=None, animation=None, video_note=None)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)


def fake_download(name, payload=b"hello drive"):
    """A download that writes the file the way the real one does, without touching the network."""
    async def download(link, folder):
        target = folder / name
        target.write_bytes(payload)
        return target
    return download


def run(coro):
    return asyncio.run(coro)


def test_link_is_saved_into_the_inbox_and_logged(bot_env, monkeypatch):
    import fetchurl

    monkeypatch.setattr(fetchurl, "download", fake_download("notes.txt"))
    store, bot = make_store(bot_env), LinkBot()

    saved = run(fetchurl.save_link(bot, store, "https://example.com/notes.txt"))

    assert saved.rec["filename"] == "notes.txt"
    assert saved.folder == "Root/Documents"  # the default inbox rule for text documents
    assert store.get_file(saved.rec["message_id"])["filename"] == "notes.txt"
    row = store.upload_log(1)[0]
    assert (row["name"], row["status"]) == ("notes.txt", "stored")


def test_a_second_copy_is_refused_until_forced(bot_env, monkeypatch):
    import fetchurl

    monkeypatch.setattr(fetchurl, "download", fake_download("same.txt"))
    store, bot = make_store(bot_env), LinkBot(unique_ids=["same-id", "same-id", "same-id"])
    run(fetchurl.save_link(bot, store, "https://example.com/same.txt"))

    with pytest.raises(fetchurl.Duplicate) as refused:
        run(fetchurl.save_link(bot, store, "https://example.com/same.txt"))
    assert str(refused.value).startswith("Already stored as same.txt in ")
    assert bot.deleted == [902]  # the duplicate copy is removed from the archive chat
    assert store.upload_log(1)[0]["status"] == "duplicate"

    forced = run(fetchurl.save_link(bot, store, "https://example.com/same.txt", force=True))
    assert forced.rec["filename"] == "same.txt"


def test_failed_links_are_logged_with_the_reason(bot_env, monkeypatch):
    import fetchurl

    async def not_found(link, folder):
        raise ValueError("The link answered with status 404.")

    monkeypatch.setattr(fetchurl, "download", not_found)
    store, bot = make_store(bot_env), LinkBot()

    with pytest.raises(ValueError, match="status 404"):
        run(fetchurl.save_link(bot, store, "https://example.com/missing.pdf"))
    row = store.upload_log(1)[0]
    assert (row["status"], row["note"]) == ("failed", "The link answered with status 404.")
    assert bot.sent == []


def test_private_and_odd_addresses_are_refused_before_any_request(tmp_path):
    import fetchurl

    for link in ["http://127.0.0.1/a.txt", "http://10.0.0.5/a.txt", "http://[::1]/a.txt",
                 "ftp://example.com/a.txt", "https://user:pass@example.com/a.txt"]:
        with pytest.raises(ValueError):
            run(fetchurl.download(link, tmp_path))


def test_the_bot_and_the_mini_app_share_one_size_limit():
    import fetchurl
    from web.common import MAX_UPLOAD

    assert fetchurl.MAX_BYTES == MAX_UPLOAD == 50 * 1000 * 1000


def test_save_endpoint_saves_then_refuses_then_accepts_force(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    import fetchurl
    import miniapp

    monkeypatch.setattr(fetchurl, "download", fake_download("page.pdf"))
    store, bot = make_store(bot_env), LinkBot(unique_ids=["pdf-1", "pdf-1", "pdf-1"])
    app = miniapp.build_web_app(bot, store, "storm_bot", bot_token=TOKEN, owner_id=42)
    head = {"X-Init-Data": signed_init_data()}

    async def go():
        async with TestClient(TestServer(app)) as client:
            async def post(payload, with_sign_in=True):
                res = await client.post("/api/save-link", json=payload, headers=head if with_sign_in else {})
                return res.status, await res.json()

            link = {"url": "https://example.com/page.pdf"}
            return [await post(link), await post(link), await post({**link, "force": True}),
                    await post({"url": "  "}), await post(link, with_sign_in=False)]

    (ok, ok_body), (again, again_body), (forced, _), (empty, _), (anon, _) = run(go())
    assert ok == 200 and ok_body["message"].startswith("✅ Saved page.pdf to ")
    assert ok_body["file"]["name"] == "page.pdf"
    assert again == 409 and "Already stored as page.pdf" in again_body["error"]
    assert forced == 200
    assert empty == 400 and anon == 401


def test_save_endpoint_turns_a_failed_download_into_a_clear_error(bot_env, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    import fetchurl
    import miniapp

    async def broken(link, folder):
        raise RuntimeError("socket reset")

    monkeypatch.setattr(fetchurl, "download", broken)
    store, bot = make_store(bot_env), LinkBot()
    app = miniapp.build_web_app(bot, store, "storm_bot", bot_token=TOKEN, owner_id=42)

    async def go():
        async with TestClient(TestServer(app)) as client:
            res = await client.post("/api/save-link", json={"url": "https://example.com/x"},
                                    headers={"X-Init-Data": signed_init_data()})
            return res.status, await res.json()

    status, body = run(go())
    assert status == 502
    assert body["error"] == "Could not save that link. Try again."


def test_offline_shell_covers_the_static_routes():
    """sw.js must keep every file the page needs, so a new static route cannot be forgotten."""
    import web.common

    sw = (ROOT / "sw.js").read_text(encoding="utf-8")
    shell = set(re.findall(r'"(/[^"]*)"', sw.split("const SHELL = [", 1)[1].split("];", 1)[0]))
    assert shell == set(web.common.STATIC) - {"/sw.js", "/preview.png"}  # the preview is only for link cards


def test_csp_allows_offline_media_from_blob_urls():
    from web.common import SECURITY_HEADERS

    policy = SECURITY_HEADERS["Content-Security-Policy"]
    assert "media-src 'self' blob:" in policy
    assert "object-src 'none'" in policy  # nothing else was loosened


def test_save_command_gives_the_same_outcomes_as_the_mini_app(bot_env, monkeypatch):
    import fetchurl

    monkeypatch.setattr(fetchurl, "download", fake_download("chat.txt"))
    store = make_store(bot_env)
    replies, tasks = [], []

    class Message:
        async def reply_text(self, text, **kw):
            replies.append(text)

    class Application:
        def create_task(self, coro, update=None):
            tasks.append(coro)

    def context(args, bot):
        return NS(args=args, bot=bot, bot_data={"store": store}, application=Application())

    def send(args, bot):
        run(fetchurl.save_command(NS(message=Message()), context(args, bot)))
        for coro in tasks:
            run(coro)
        tasks.clear()

    bot = LinkBot(unique_ids=["chat-1", "chat-1"])
    send([], bot)
    send(["https://example.com/chat.txt"], bot)
    send(["https://example.com/chat.txt"], bot)
    send(["https://example.com/chat.txt", "force"], bot)

    assert replies[0] == "Use: /save https://example.com/file.pdf"
    assert replies[1] == "✅ Saved chat.txt to Root/Documents."
    assert replies[2].startswith("⚠ Already stored as chat.txt in Root/Documents.")
    assert replies[2].endswith("To store it again, send: /save https://example.com/chat.txt force")
    assert replies[3] == "✅ Saved chat.txt to Root/Documents."
