from datetime import datetime, timedelta

import pytest

from paths import IST
from store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "meta.sqlite3")
    yield s
    s.close()


def rec(mid, name, folder="Root", type_="document", size=10, stored_at=None, **extra):
    d = {
        "message_id": mid,
        "filename": name,
        "folder": folder,
        "type": type_,
        "file_size": size,
        "stored_at": stored_at or f"2026-01-{mid:02d}T10:00:00+05:30",
    }
    d.update(extra)
    return d


def test_root_exists_on_init(store):
    assert store.folder_exists("Root")
    assert "Root" in store.all_folder_paths()


def test_add_get_roundtrip_and_favourite_bool(store):
    store.add_file(rec(1, "a.pdf", favourite=True))
    item = store.get_file(1)
    assert item["filename"] == "a.pdf"
    assert item["favourite"] is True
    assert isinstance(item["message_id"], int)
    assert store.get_file(999) is None


def test_list_files_is_direct_children_only(store):
    store.add_file(rec(1, "top.pdf", folder="Root"))
    store.add_file(rec(2, "nested.pdf", folder="Root/A"))
    assert [f["filename"] for f in store.list_files("Root")] == ["top.pdf"]
    assert [f["filename"] for f in store.list_files("Root/A")] == ["nested.pdf"]


def test_list_files_sort_orders(store):
    store.add_file(rec(1, "b.txt", stored_at="2026-01-01T10:00:00+05:30"))
    store.add_file(rec(2, "A.txt", stored_at="2026-01-03T10:00:00+05:30"))
    store.add_file(rec(3, "c.txt", stored_at="2026-01-02T10:00:00+05:30"))
    assert [f["message_id"] for f in store.list_files("Root", "newest")] == [2, 3, 1]
    assert [f["message_id"] for f in store.list_files("Root", "oldest")] == [1, 3, 2]
    assert [f["filename"] for f in store.list_files("Root", "alpha")] == ["A.txt", "b.txt", "c.txt"]
    with pytest.raises(ValueError):
        store.list_files("Root", "random")


def test_list_subfolders_union_of_folder_rows_and_files(store):
    store.create_folder("Root/Empty")
    store.add_file(rec(1, "x", folder="Root/Full/Deep"))
    assert store.list_subfolders("Root") == ["Empty", "Full"]
    assert store.list_subfolders("Root/Full") == ["Deep"]


def test_empty_folder_persists(store):
    store.create_folder("Root/Empty")
    assert store.folder_exists("Root/Empty")
    assert store.direct_file_count("Root/Empty") == 0


def test_rename_folder_updates_children_and_files(store):
    store.add_file(rec(1, "a", folder="Root/Work"))
    store.add_file(rec(2, "b", folder="Root/Work/2024"))
    store.add_file(rec(3, "c", folder="Root/Other"))
    updated = store.rename_folder("Root/Work", "Root/Office")
    assert updated == 2
    assert store.get_file(1)["folder"] == "Root/Office"
    assert store.get_file(2)["folder"] == "Root/Office/2024"
    assert store.get_file(3)["folder"] == "Root/Other"
    assert not store.folder_exists("Root/Work")
    assert store.folder_exists("Root/Office/2024")


def test_rename_folder_clash_and_root_raise(store):
    store.create_folder("Root/A")
    store.create_folder("Root/B")
    with pytest.raises(ValueError):
        store.rename_folder("Root/A", "Root/B")
    with pytest.raises(ValueError):
        store.rename_folder("Root", "Root/X")


def test_move_folder_success_returns_new_path(store):
    store.add_file(rec(1, "a", folder="Root/A/Sub"))
    store.create_folder("Root/Dest")
    count, new_path = store.move_folder("Root/A", "Root/Dest")
    assert new_path == "Root/Dest/A"
    assert count == 1
    assert store.get_file(1)["folder"] == "Root/Dest/A/Sub"


def test_move_folder_into_itself_raises(store):
    store.create_folder("Root/A/B")
    with pytest.raises(ValueError):
        store.move_folder("Root/A", "Root/A/B")
    with pytest.raises(ValueError):
        store.move_folder("Root/A", "Root/A")


def test_move_folder_name_clash_raises(store):
    store.create_folder("Root/A")
    store.create_folder("Root/Dest/A")
    with pytest.raises(ValueError):
        store.move_folder("Root/A", "Root/Dest")


def test_move_files(store):
    store.add_file(rec(1, "a", folder="Root"))
    store.add_file(rec(2, "b", folder="Root"))
    assert store.move_files([1, 2], "Root/New") == 2
    assert store.direct_file_count("Root/New") == 2
    assert store.direct_file_count("Root") == 0


def test_trash_restore_round_trip(store):
    store.add_file(rec(1, "a", folder="Root/A"))
    store.trash_file(1)
    assert store.list_files("Root/A") == []
    assert store.search("a") == []
    trashed = store.list_trash()
    assert [t["message_id"] for t in trashed] == [1]
    assert trashed[0]["trash_origin"] == "Root/A"
    assert store.restore_file(1) is True
    item = store.get_file(1)
    assert item["deleted_at"] is None
    assert item["trash_origin"] is None
    assert item["folder"] == "Root/A"
    assert store.restore_file(1) is False


def test_restore_recreates_folder_when_missing(store):
    store.add_file(rec(1, "a", folder="Root/Gone"))
    store.trash_folder_tree("Root/Gone")
    assert not store.folder_exists("Root/Gone")
    store.restore_file(1)
    assert store.folder_exists("Root/Gone")
    assert store.direct_file_count("Root/Gone") == 1


def test_purge_trash_removes_old_entries_only(store):
    store.add_file(rec(1, "old"))
    store.add_file(rec(2, "fresh"))
    store.trash_file(1)
    store.trash_file(2)
    old = (datetime.now(IST) - timedelta(days=40)).isoformat(timespec="seconds")
    store.update_file(1, deleted_at=old)
    purged = store.purge_trash(older_than_days=30)
    assert purged == [1]
    assert store.get_file(1) is None
    assert store.get_file(2) is not None


def test_folder_tree_trash_and_restore(store):
    store.add_file(rec(1, "a", folder="Root/A"))
    store.add_file(rec(2, "b", folder="Root/A/B"))
    store.add_file(rec(3, "keep", folder="Root/Keep"))
    ids = store.trash_folder_tree("Root/A")
    assert sorted(ids) == [1, 2]
    assert store.tree_file_count("Root/A") == 0
    assert store.list_subfolders("Root") == ["Keep"]
    assert store.get_file(3)["deleted_at"] is None
    for mid in ids:
        assert store.restore_file(mid)
    assert store.tree_file_count("Root/A") == 2
    assert store.get_file(2)["folder"] == "Root/A/B"
    assert store.folder_exists("Root/A/B")


def test_hard_delete_folder_tree_includes_trashed(store):
    store.add_file(rec(1, "a", folder="Root/A"))
    store.add_file(rec(2, "b", folder="Root/A"))
    store.trash_file(2)
    ids = store.hard_delete_folder_tree("Root/A")
    assert sorted(ids) == [1, 2]
    assert not store.folder_exists("Root/A")
    assert store.all_files(include_trashed=True) == []


def test_unique_name_numbering_and_type_scope(store):
    store.add_file(rec(1, "a.pdf", folder="Root", type_="document"))
    assert store.unique_name("Root", "document", "a.pdf") == "a.pdf (1)"
    store.add_file(rec(2, "a.pdf (1)", folder="Root", type_="document"))
    assert store.unique_name("Root", "document", "a.pdf") == "a.pdf (2)"
    assert store.unique_name("Root", "image", "a.pdf") == "a.pdf"
    assert store.unique_name("Root/Other", "document", "a.pdf") == "a.pdf"


def test_search_scoped_to_folder_tree(store):
    store.add_file(rec(1, "Invoice A", folder="Root/A"))
    store.add_file(rec(2, "invoice B", folder="Root/A/B"))
    store.add_file(rec(3, "invoice C", folder="Root/AB"))
    store.add_file(rec(4, "invoice D", folder="Root"))
    names = lambda items: sorted(i["filename"] for i in items)
    assert names(store.search("invoice", folder="Root/A")) == ["Invoice A", "invoice B"]
    assert names(store.search("invoice", folder="Root")) == [
        "Invoice A", "invoice B", "invoice C", "invoice D",
    ]
    assert names(store.search("invoice", folder="Root/A", file_type="image")) == []


def test_search_excludes_trashed(store):
    store.add_file(rec(1, "gone report"))
    store.trash_file(1)
    assert store.search("report") == []


def test_recent_favourites_and_duplicates(store):
    store.add_file(rec(1, "a", stored_at="2026-01-01T10:00:00+05:30", file_unique_id="u1"))
    store.add_file(rec(2, "b", stored_at="2026-01-02T10:00:00+05:30", favourite=True, file_unique_id="u1"))
    assert [r["message_id"] for r in store.recent(1)] == [2]
    assert [f["message_id"] for f in store.favourites()] == [2]
    assert sorted(d["message_id"] for d in store.find_duplicates("u1")) == [1, 2]
    assert store.find_duplicates(None) == []


def test_update_file_rejects_unknown_fields(store):
    store.add_file(rec(1, "a"))
    with pytest.raises(ValueError):
        store.update_file(1, bogus=1)
    assert store.update_file(1, filename="renamed") is True
    assert store.get_file(1)["filename"] == "renamed"


def test_share_token_reuse_expiry_and_revoke(store):
    store.add_file(rec(1, "a"))
    token = store.get_or_create_share_token(1)
    assert len(token) >= 20
    assert store.get_or_create_share_token(1) == token
    assert store.find_by_share_token(token)["message_id"] == 1
    store.revoke_share_token(1)
    assert store.find_by_share_token(token) is None


def test_share_token_expired_is_rejected_and_regenerated(store):
    store.add_file(rec(1, "a"))
    token = store.get_or_create_share_token(1, ttl_hours=-1)
    assert store.find_by_share_token(token) is None
    new_token = store.get_or_create_share_token(1, ttl_hours=24)
    assert new_token != token
    assert store.find_by_share_token(new_token)["message_id"] == 1


def test_trashed_file_share_token_rejected(store):
    store.add_file(rec(1, "a"))
    token = store.get_or_create_share_token(1)
    store.trash_file(1)
    assert store.find_by_share_token(token) is None


def test_totals_and_aggregates_exclude_trashed(store):
    store.add_file(rec(1, "a", folder="Root/A", size=100, type_="image"))
    store.add_file(rec(2, "b", folder="Root/A", size=50, type_="video"))
    store.add_file(rec(3, "c", folder="Root", size=7, type_="image"))
    store.trash_file(2)
    assert store.totals() == (2, 107)
    assert store.tree_size("Root/A") == 100
    assert store.tree_file_count("Root") == 2
    assert store.direct_file_count("Root/A") == 1
    assert store.type_sizes("Root") == {"image": 107}


def test_size_snapshot_upsert_and_history(store):
    assert store.size_history() == []
    store.record_size_snapshot(100, 2)
    store.record_size_snapshot(250, 5)
    history = store.size_history(days=30)
    assert len(history) == 1
    assert history[0][1] == 250
    day = history[0][0]
    assert len(day) == 10 and day[4] == "-"


def test_snapshot_to_creates_readable_copy(store, tmp_path):
    store.add_file(rec(1, "a"))
    dest = tmp_path / "backups" / "copy.sqlite3"
    store.snapshot_to(dest)
    copy = Store(dest)
    try:
        assert copy.get_file(1)["filename"] == "a"
    finally:
        copy.close()


def test_persistence_across_reopen(tmp_path):
    path = tmp_path / "meta.sqlite3"
    s = Store(path)
    s.add_file(rec(1, "kept", folder="Root/P"))
    s.close()
    s2 = Store(path)
    try:
        assert s2.get_file(1)["folder"] == "Root/P"
    finally:
        s2.close()
