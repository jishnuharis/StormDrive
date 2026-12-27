"""Typed answers to the bot's prompts."""

import pytest
from test_features import setup


def test_new_folder_rejects_slash_then_creates(bot_env):
    handlers, store, _bot, _ctx, _tap, say = setup(bot_env)
    handlers.st_for(42).update(pending="new_folder", path="Root")
    say("a/b")
    assert not store.folder_exists("Root/a/b")
    say("Taxes")
    assert store.folder_exists("Root/Taxes")


def test_rename_file_keeps_the_extension(bot_env):
    handlers, store, _bot, _ctx, _tap, say = setup(bot_env)
    handlers.st_for(42).update(pending="rename_file", pending_data=1)
    say("report")
    assert store.get_file(1)["filename"] == "report.pdf"


@pytest.mark.parametrize("pending, column", [("set_tag", "tags"), ("set_note", "note")])
def test_tags_and_notes_can_be_set_and_cleared(bot_env, pending, column):
    handlers, store, _bot, _ctx, _tap, say = setup(bot_env)
    handlers.st_for(42).update(pending=pending, pending_data=1)
    say("college")
    assert store.get_file(1)[column] == "college"
    handlers.st_for(42).update(pending=pending, pending_data=1)
    say("-")
    assert store.get_file(1)[column] is None


def test_too_long_text_changes_nothing(bot_env):
    handlers, store, _bot, _ctx, _tap, say = setup(bot_env)
    handlers.st_for(42).update(pending="rename_file", pending_data=1)
    say("x" * 201)
    assert store.get_file(1)["filename"] == "a.pdf"


def test_bulk_rename_and_bulk_tag(bot_env):
    handlers, store, _bot, _ctx, _tap, say = setup(bot_env)
    handlers.st_for(42).update(pending="bulk_rename", pending_data=[1, 3])
    say("doc")
    assert {store.get_file(1)["filename"], store.get_file(3)["filename"]} == {"doc 1.pdf", "doc 2.txt"}
    handlers.st_for(42).update(pending="bulk_tag", pending_data=[1, 3])
    say("work")
    assert store.get_file(3)["tags"] == "work"
