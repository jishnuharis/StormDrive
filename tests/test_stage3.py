"""Stage 3: caption shortcuts, Inbox rules, timeline view and inline search."""

from types import SimpleNamespace as N

from test_handlers import FakeBot, make_context, make_store, run
from test_handlers import bot_env  # noqa: F401


def test_plain_caption_is_still_the_file_name():
    from captions import parse_caption

    assert parse_caption("holiday photo") == (None, [], "holiday photo")
    assert parse_caption("  notes #exam ") == (None, [], "notes #exam")
    assert parse_caption(None) == (None, [], "")


def test_folder_and_tags_are_read_from_the_caption():
    from captions import parse_caption

    assert parse_caption("/College/CN #exam") == ("Root/College/CN", ["exam"], "")
    assert parse_caption("/College/CN notes.pdf #Exam #exam") == (
        "Root/College/CN", ["exam"], "notes.pdf")


def test_bad_folder_shortcuts_are_ignored():
    from captions import parse_caption

    assert parse_caption("/ notes") == (None, [], "/ notes")
    assert parse_caption("/../etc notes") == (None, [], "/../etc notes")


def _named(store, name):
    (rec,) = [f for f in store.all_files() if f["filename"] == name]
    return rec


def _doc_message(caption, name="x.pdf", uid="cap-1", mid=77):
    doc = N(file_name=name, file_unique_id=uid, file_size=10, thumbnail=None, file_id="f")
    replies = []

    async def reply_text(text, **kw):
        replies.append(text)

    return N(caption=caption, document=doc, video=None, audio=None, voice=None, sticker=None,
             photo=None, chat=N(id=42), message_id=mid, from_user=N(id=42), reply_text=reply_text)


def test_caption_shortcut_sets_folder_tags_and_name(bot_env):
    import handlers

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    msg = _doc_message("/College/CN notes.pdf #exam")
    run(handlers.store_media(ctx, msg, "Root"))
    rec = _named(store, "notes.pdf")
    assert rec["folder"] == "Root/College/CN"
    assert rec["filename"] == "notes.pdf"
    assert rec["tags"] == "exam"
    assert rec["type"] == "document"


def test_caption_without_shortcut_keeps_old_behaviour(bot_env):
    import handlers

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    run(handlers.store_media(ctx, _doc_message("my report.pdf", mid=78), "Root/Work"))
    rec = _named(store, "my report.pdf")
    assert rec["folder"] == "Root/Work"
    assert rec["filename"] == "my report.pdf"
    assert not rec["tags"]


def test_route_inbox_by_type_and_name(monkeypatch):
    import inbox_rules

    assert inbox_rules.route_inbox("a.pdf", "document") == "Root/Documents"
    assert inbox_rules.route_inbox("cat.jpg", "photo") == "Root/Media"
    assert inbox_rules.route_inbox("clip.mp4", "video") == "Root/Media"
    assert inbox_rules.route_inbox("song.mp3", "audio") == "Root/Music"
    assert inbox_rules.route_inbox("blob.bin", "other") is None
    monkeypatch.setattr(inbox_rules, "NAME_RULES", [("*invoice*", "Root/Finance")])
    assert inbox_rules.route_inbox("May Invoice.pdf", "document") == "Root/Finance"


def test_inbox_upload_moves_to_its_type_folder(bot_env):
    import handlers

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    run(handlers.store_media(ctx, _doc_message("", name="guide.pdf", uid="inb-1", mid=79),
                             "Root/Inbox"))
    assert _named(store, "guide.pdf")["folder"] == "Root/Documents"
    assert store.folder_exists("Root/Documents")


def test_inbox_upload_without_a_rule_stays_in_inbox(bot_env):
    import handlers

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    run(handlers.store_media(ctx, _doc_message("", name="data.bin", uid="inb-2", mid=80),
                             "Root/Inbox"))
    assert _named(store, "data.bin")["folder"] == "Root/Inbox"


def test_caption_folder_overrides_inbox_rules(bot_env):
    import handlers

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    run(handlers.store_media(ctx, _doc_message("/Work/Q1 q1.pdf", name="q1.pdf", uid="inb-3", mid=81),
                             "Root/Inbox"))
    assert _named(store, "q1.pdf")["folder"] == "Root/Work/Q1"


def test_timeline_bounds_for_today_week_and_month():
    from datetime import datetime

    from config import IST
    from timeline import bounds_for

    now = datetime(2026, 12, 27, 12, 40, tzinfo=IST)  # a Sunday
    assert bounds_for("t", now) == ("Today", "2026-12-27T00:00:00", "2026-12-28T00:00:00")
    assert bounds_for("w", now) == ("This week", "2026-12-21T00:00:00", "2026-12-28T00:00:00")
    assert bounds_for("m:2026-12", now) == ("December 2026", "2026-12-01T00:00:00", "2027-01-01T00:00:00")
    assert bounds_for("m:2026-02", now)[2] == "2026-03-01T00:00:00"
    assert bounds_for("m:2026-13", now) is None


def test_timeline_rejects_bad_keys():
    from datetime import datetime

    from config import IST
    from timeline import bounds_for

    now = datetime(2026, 12, 27, 12, 40, tzinfo=IST)
    assert bounds_for("x", now) is None
    assert bounds_for("m:bad", now) is None


def test_stored_between_and_months_skip_trashed(bot_env):
    store = make_store(bot_env)
    store.add_file({"message_id": 10, "filename": "a.pdf", "folder": "Root", "type": "document",
                    "stored_at": "2026-12-27T09:00:00+05:30"})
    store.add_file({"message_id": 11, "filename": "b.pdf", "folder": "Root", "type": "document",
                    "stored_at": "2026-12-27T20:00:00+05:30"})
    store.add_file({"message_id": 12, "filename": "old.pdf", "folder": "Root", "type": "document",
                    "stored_at": "2026-11-30T23:59:00+05:30"})
    store.trash_file(11)
    today = store.stored_between("2026-12-27T00:00:00", "2026-12-28T00:00:00")
    assert [f["filename"] for f in today] == ["a.pdf"]
    months = dict(store.stored_months())
    # make_store seeds three December files, so December has four live files.
    assert months["2026-12"] == 4 and months["2026-11"] == 1


def test_timeline_screen_lists_stored_files(bot_env):
    import handlers
    from test_handlers import FakeQuery

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    query = FakeQuery("m:timeline")
    run(handlers.on_callback(N(callback_query=query), ctx))
    assert query.edits and "Timeline" in query.edits[-1]
    query = FakeQuery("tl:m:2026-12")
    run(handlers.on_callback(N(callback_query=query), ctx))
    assert query.edits and "December 2026" in query.edits[-1]


class _Query:
    def __init__(self, text, uid=42):
        self.query = text
        self.from_user = N(id=uid)
        self.answers = []

    async def answer(self, results, cache_time=0, is_personal=False):
        self.answers.append((results, cache_time))


def test_store_records_the_file_id_for_inline_sending(bot_env):
    import handlers

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    run(handlers.store_media(ctx, _doc_message("", name="deck.pdf", uid="inl-1", mid=90), "Root"))
    rec = _named(store, "deck.pdf")
    assert rec["send_file_id"] == "f" and rec["send_kind"] == "document"


def test_inline_results_use_the_stored_file_ids(bot_env):
    from telegram import InlineQueryResultCachedDocument, InlineQueryResultCachedVideo

    import inline

    store = make_store(bot_env)
    store.add_file({"message_id": 20, "filename": "notes.pdf", "folder": "Root", "type": "document",
                    "send_file_id": "doc-fid", "send_kind": "document"})
    store.add_file({"message_id": 21, "filename": "notes clip.mp4", "folder": "Root", "type": "video",
                    "send_file_id": "vid-fid", "send_kind": "video"})
    store.add_file({"message_id": 22, "filename": "notes old.pdf", "folder": "Root", "type": "document"})
    results = inline.results_for(store, "notes")
    assert {type(r) for r in results} == {InlineQueryResultCachedVideo, InlineQueryResultCachedDocument}
    ids = {r.id: r for r in results}
    assert ids["20"].document_file_id == "doc-fid"
    assert ids["21"].video_file_id == "vid-fid"
    assert "22" not in ids  # stored before this feature, so it has no file ID yet


def test_only_the_owner_gets_inline_results(bot_env):
    import handlers

    store, bot = make_store(bot_env), FakeBot()
    ctx = make_context(store, bot)
    owner, other = _Query("work"), _Query("work", uid=99)
    run(handlers.on_inline(N(inline_query=owner), ctx))
    run(handlers.on_inline(N(inline_query=other), ctx))
    assert owner.answers and owner.answers[0][1] == 5
    assert other.answers == [([], 0)]
