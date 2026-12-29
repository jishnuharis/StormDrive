"""SQLite-backed metadata store for StormDrive.

Every public method is safe to call from concurrent handlers: writes run in
``BEGIN IMMEDIATE`` transactions guarded by a re-entrant lock.
"""

from __future__ import annotations

import secrets
import os
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Iterator

from paths import IST, ROOT, child_path, is_within, normalize_path, now_ist_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    message_id      INTEGER PRIMARY KEY,
    filename        TEXT NOT NULL,
    folder          TEXT NOT NULL,
    type            TEXT NOT NULL DEFAULT 'other',
    stored_at       TEXT,
    file_size       INTEGER,
    favourite       INTEGER NOT NULL DEFAULT 0,
    share_token     TEXT UNIQUE,
    share_expires_at TEXT,
    duration        INTEGER,
    thumb_file_id   TEXT,
    card_file_id    TEXT,
    file_unique_id  TEXT,
    deleted_at      TEXT,
    trash_origin    TEXT,
    tags            TEXT,
    note            TEXT,
    share_once      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_files_folder ON files(folder);
CREATE INDEX IF NOT EXISTS idx_files_unique ON files(file_unique_id);
CREATE INDEX IF NOT EXISTS idx_files_share ON files(share_token);

CREATE TABLE IF NOT EXISTS folders (
    path       TEXT PRIMARY KEY,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS file_parts (
    message_id INTEGER NOT NULL, idx INTEGER NOT NULL, part_id INTEGER NOT NULL, size INTEGER NOT NULL,
    PRIMARY KEY (message_id, idx));
CREATE TABLE IF NOT EXISTS pins (path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS inbox_rules (pattern TEXT PRIMARY KEY, folder TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS folder_style (path TEXT PRIMARY KEY, color TEXT NOT NULL, icon TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recent_folders (path TEXT PRIMARY KEY, seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS opened (message_id INTEGER PRIMARY KEY, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ended_shares (label TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS upload_log (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    folder     TEXT NOT NULL,
    size       INTEGER,
    status     TEXT NOT NULL,
    note       TEXT,
    message_id INTEGER,
    at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS folder_shares (
    path       TEXT PRIMARY KEY,
    token      TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    once       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS doc_text (message_id INTEGER PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS link_options (token TEXT PRIMARY KEY, password TEXT, opens INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS size_history (
    day         TEXT PRIMARY KEY,
    total_bytes INTEGER NOT NULL,
    file_count  INTEGER NOT NULL
);
"""

FILE_COLUMNS = (
    "message_id", "filename", "folder", "type", "stored_at", "file_size",
    "favourite", "share_token", "share_expires_at", "duration", "thumb_file_id",
    "card_file_id", "file_unique_id", "deleted_at", "trash_origin",
    "tags", "note", "share_once", "send_file_id", "send_kind", "modified_at",
    "extension",
)
UPDATABLE_COLUMNS = set(FILE_COLUMNS) - {"message_id"}


def _row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["favourite"] = bool(d.get("favourite"))
    return d


def _folder_prefix_clause(column: str = "folder") -> str:
    # Matches the folder itself or any descendant, without LIKE escaping issues.
    return f"({column} = ? OR substr({column}, 1, ?) = ?)"


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._open()

    def _open(self) -> None:
        self._conn = sqlite3.connect(
            str(self.db_path), check_same_thread=False, isolation_level=None
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        # So that INSERT OR REPLACE also removes the old row from the search index.
        self._conn.execute("PRAGMA recursive_triggers=ON")
        self._conn.create_function("fold", 1, lambda s: (s or "").lower(), deterministic=True)
        self._conn.executescript(SCHEMA)
        # Databases made by older versions are missing the newer columns.
        have = {r["name"] for r in self._conn.execute("PRAGMA table_info(files)")}
        for column, kind in (("tags", "TEXT"), ("note", "TEXT"), ("share_once", "INTEGER"),
                             ("send_file_id", "TEXT"), ("send_kind", "TEXT"),
                             ("modified_at", "TEXT"), ("extension", "TEXT")):
            if column not in have:
                self._conn.execute(f"ALTER TABLE files ADD COLUMN {column} {kind}")
        # Stamp a change to what the user sees; runs for bot and Mini App edits alike.
        self._conn.execute(
            "CREATE TRIGGER IF NOT EXISTS files_modified AFTER UPDATE OF filename, folder, type, tags, note"
            " ON files BEGIN UPDATE files SET modified_at ="
            " strftime('%Y-%m-%dT%H:%M:%S+05:30', 'now', '+330 minutes')"
            " WHERE message_id = NEW.message_id; END")
        with self._tx() as c:
            self._ensure_folder_conn(c, ROOT)
        # Only tagged files are in this index, so the Tags screens do not read every record.
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_files_tagged ON files(tags) WHERE tags IS NOT NULL")
        self._open_search_index()

    def _open_search_index(self) -> None:
        """A trigram index over names, tags and notes, kept up to date by triggers."""
        try:
            fresh = not self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'files_fts'").fetchone()
            add = "INSERT INTO files_fts(rowid, filename, tags, note) VALUES (new.message_id, new.filename, new.tags, new.note);"
            drop = ("INSERT INTO files_fts(files_fts, rowid, filename, tags, note) "
                    "VALUES ('delete', old.message_id, old.filename, old.tags, old.note);")
            with self._tx() as c:
                c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5("
                          "filename, tags, note, content='files', content_rowid='message_id', tokenize='trigram')")
                c.execute(f"CREATE TRIGGER IF NOT EXISTS files_fts_add AFTER INSERT ON files BEGIN {add} END")
                c.execute(f"CREATE TRIGGER IF NOT EXISTS files_fts_drop AFTER DELETE ON files BEGIN {drop} END")
                c.execute("CREATE TRIGGER IF NOT EXISTS files_fts_change AFTER UPDATE OF filename, tags, note"
                          f" ON files BEGIN {drop} {add} END")
                if fresh:
                    c.execute("INSERT INTO files_fts(files_fts) VALUES ('rebuild')")
            self._fts = True
        except sqlite3.OperationalError:  # an SQLite built without FTS5 or the trigram tokenizer
            self._fts = False

    # ------------------------------------------------------------------
    # plumbing
    # ------------------------------------------------------------------

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def _query(self, sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def _ensure_folder_conn(self, conn: sqlite3.Connection, path: str) -> None:
        path = normalize_path(path)
        parts = path.split("/")
        now = now_ist_iso()
        for i in range(1, len(parts) + 1):
            conn.execute(
                "INSERT OR IGNORE INTO folders(path, created_at) VALUES (?, ?)",
                ("/".join(parts[:i]), now),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def replace_database(self, source: Path, keep_as: Path) -> None:
        """Swap in the database file at ``source``, keeping the current one at ``keep_as``.

        The bot and the Mini App share this object, so it is reopened rather than replaced.
        """
        with self._lock:
            self.snapshot_to(keep_as)
            self._conn.close()
            try:
                for suffix in ("-wal", "-shm"):
                    Path(f"{self.db_path}{suffix}").unlink(missing_ok=True)
                os.replace(source, self.db_path)
                self._open()
            except Exception:
                for suffix in ("-wal", "-shm"):
                    Path(f"{self.db_path}{suffix}").unlink(missing_ok=True)
                shutil.copy2(keep_as, self.db_path)
                self._open()
                raise

    def snapshot_to(self, dest: str | Path) -> None:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            target = sqlite3.connect(str(dest))
            try:
                self._conn.backup(target)
            finally:
                target.close()

    # ------------------------------------------------------------------
    # folders
    # ------------------------------------------------------------------

    def inbox_rules(self) -> list[tuple[str, str]]:
        return [(r["pattern"], r["folder"]) for r in self._query("SELECT pattern, folder FROM inbox_rules ORDER BY rowid")]

    def set_inbox_rule(self, pattern: str, folder: str | None) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM inbox_rules WHERE pattern = ?", (pattern,))
            if folder:
                c.execute("INSERT INTO inbox_rules VALUES (?, ?)", (pattern, normalize_path(folder)))

    def ensure_folder(self, path: str) -> None:
        with self._tx() as c:
            self._ensure_folder_conn(c, path)

    def create_folder(self, path: str) -> None:
        self.ensure_folder(path)

    def set_folder_style(self, path: str, color: str, icon: str) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO folder_style VALUES (?, ?, ?)", (normalize_path(path), color, icon))

    def folder_styles(self) -> dict[str, dict]:
        rows = self._query("SELECT path, color, icon FROM folder_style")
        return {r["path"]: {"color": r["color"], "icon": r["icon"]} for r in rows}

    def all_folder_paths(self) -> set[str]:
        paths = {r["path"] for r in self._query("SELECT path FROM folders")}
        paths |= {
            r["folder"]
            for r in self._query("SELECT DISTINCT folder FROM files WHERE deleted_at IS NULL")
        }
        return {normalize_path(p) for p in paths}

    def folder_exists(self, path: str) -> bool:
        path = normalize_path(path)
        if self._query("SELECT 1 FROM folders WHERE path = ?", (path,)):
            return True
        return bool(self._query(
            "SELECT 1 FROM files WHERE folder = ? AND deleted_at IS NULL LIMIT 1", (path,)
        ))

    def list_subfolders(self, path: str) -> list[str]:
        path = normalize_path(path)
        prefix = path + "/"
        children: set[str] = set()
        for p in self.all_folder_paths():
            if p.startswith(prefix):
                rest = p[len(prefix):]
                if rest:
                    children.add(rest.split("/", 1)[0])
        return sorted(children)

    def rename_folder(self, old_path: str, new_path: str) -> int:
        old_path = normalize_path(old_path)
        new_path = normalize_path(new_path)
        if old_path == ROOT:
            raise ValueError("Cannot rename Root")
        if is_within(new_path, old_path):
            raise ValueError("Cannot rename a folder into itself")
        if new_path != old_path and self.folder_exists(new_path):
            raise ValueError(f"Folder already exists: {new_path}")

        def remap(p: str) -> str:
            return new_path + p[len(old_path):]

        with self._tx() as c:
            folder_rows = c.execute(
                "SELECT path, created_at FROM folders WHERE path = ? OR substr(path, 1, ?) = ?",
                (old_path, len(old_path) + 1, old_path + "/"),
            ).fetchall()
            c.execute(
                "DELETE FROM folders WHERE path = ? OR substr(path, 1, ?) = ?",
                (old_path, len(old_path) + 1, old_path + "/"),
            )
            for row in folder_rows:
                c.execute(
                    "INSERT OR REPLACE INTO folders(path, created_at) VALUES (?, ?)",
                    (remap(row["path"]), row["created_at"]),
                )
            self._ensure_folder_conn(c, new_path)
            for table in ("pins", "recent_folders", "folder_shares", "folder_style"):
                for row in c.execute(
                    f"SELECT path FROM {table} WHERE {_folder_prefix_clause('path')}",
                    (old_path, len(old_path) + 1, old_path + "/"),
                ).fetchall():
                    c.execute(f"UPDATE OR REPLACE {table} SET path = ? WHERE path = ?",
                              (remap(row["path"]), row["path"]))
            file_rows = c.execute(
                f"SELECT message_id, folder, trash_origin FROM files WHERE {_folder_prefix_clause()}",
                (old_path, len(old_path) + 1, old_path + "/"),
            ).fetchall()
            for row in file_rows:
                origin = row["trash_origin"]
                if origin and is_within(origin, old_path):
                    origin = remap(normalize_path(origin))
                c.execute(
                    "UPDATE files SET folder = ?, trash_origin = ? WHERE message_id = ?",
                    (remap(row["folder"]), origin, row["message_id"]),
                )
            return len(file_rows)

    def move_folder(self, old_path: str, new_parent: str) -> tuple[int, str]:
        old_path = normalize_path(old_path)
        new_parent = normalize_path(new_parent)
        if old_path == ROOT:
            raise ValueError("Cannot move Root")
        if is_within(new_parent, old_path):
            raise ValueError("Cannot move a folder into itself")
        name = old_path.rsplit("/", 1)[-1]
        new_path = child_path(new_parent, name)
        if new_path == old_path:
            return 0, old_path
        if self.folder_exists(new_path):
            raise ValueError(f"Folder already exists: {new_path}")
        self.ensure_folder(new_parent)
        updated = self.rename_folder(old_path, new_path)
        return updated, new_path

    def delete_folder_tree_rows(self, path: str) -> None:
        path = normalize_path(path)
        with self._tx() as c:
            for table in ("pins", "recent_folders", "folder_shares"):
                c.execute(f"DELETE FROM {table} WHERE {_folder_prefix_clause('path')}",
                          (path, len(path) + 1, path + "/"))
            if path == ROOT:
                c.execute("DELETE FROM folders WHERE path != ?", (ROOT,))
            else:
                c.execute(
                    "DELETE FROM folders WHERE path = ? OR substr(path, 1, ?) = ?",
                    (path, len(path) + 1, path + "/"),
                )

    def hard_delete_folder_tree(self, path: str) -> list[int]:
        path = normalize_path(path)
        with self._tx() as c:
            rows = c.execute(
                f"SELECT message_id FROM files WHERE {_folder_prefix_clause()}",
                (path, len(path) + 1, path + "/"),
            ).fetchall()
            ids = [r["message_id"] for r in rows]
            c.execute(
                f"DELETE FROM files WHERE {_folder_prefix_clause()}",
                (path, len(path) + 1, path + "/"),
            )
        self.delete_folder_tree_rows(path)
        return ids

    def trash_folder_tree(self, path: str) -> list[int]:
        path = normalize_path(path)
        now = now_ist_iso()
        with self._tx() as c:
            rows = c.execute(
                f"SELECT message_id FROM files WHERE deleted_at IS NULL AND {_folder_prefix_clause()}",
                (path, len(path) + 1, path + "/"),
            ).fetchall()
            ids = [r["message_id"] for r in rows]
            c.execute(
                f"""UPDATE files SET deleted_at = ?, trash_origin = folder
                    WHERE deleted_at IS NULL AND {_folder_prefix_clause()}""",
                (now, path, len(path) + 1, path + "/"),
            )
        self.delete_folder_tree_rows(path)
        return ids

    # ------------------------------------------------------------------
    # files
    # ------------------------------------------------------------------

    def add_file(self, rec: dict) -> None:
        values = self._normalise_record(rec)
        with self._tx() as c:
            self._ensure_folder_conn(c, values["folder"])
            placeholders = ", ".join("?" for _ in FILE_COLUMNS)
            c.execute(
                f"INSERT OR REPLACE INTO files ({', '.join(FILE_COLUMNS)}) VALUES ({placeholders})",
                [values[k] for k in FILE_COLUMNS],
            )

    def add_file_if_absent(self, rec: dict) -> bool:
        values = self._normalise_record(rec)
        with self._tx() as c:
            self._ensure_folder_conn(c, values["folder"])
            placeholders = ", ".join("?" for _ in FILE_COLUMNS)
            cur = c.execute(
                f"INSERT OR IGNORE INTO files ({', '.join(FILE_COLUMNS)}) VALUES ({placeholders})",
                [values[k] for k in FILE_COLUMNS],
            )
            return cur.rowcount > 0

    def _normalise_record(self, rec: dict) -> dict:
        values = {k: rec.get(k) for k in FILE_COLUMNS}
        values["message_id"] = int(values["message_id"])
        values["folder"] = normalize_path(values["folder"])
        values["type"] = values["type"] or "other"
        values["stored_at"] = values["stored_at"] or now_ist_iso()
        values["favourite"] = 1 if rec.get("favourite") else 0
        if values["file_size"] is not None:
            values["file_size"] = int(values["file_size"])
        return values

    def get_file(self, message_id: int) -> dict | None:
        rows = self._query("SELECT * FROM files WHERE message_id = ?", (int(message_id),))
        return _row_to_dict(rows[0]) if rows else None

    def update_file(self, message_id: int, **fields) -> bool:
        unknown = set(fields) - UPDATABLE_COLUMNS
        if unknown:
            raise ValueError(f"Unknown file fields: {sorted(unknown)}")
        if not fields:
            return False
        if "folder" in fields:
            fields["folder"] = normalize_path(fields["folder"])
        if "favourite" in fields:
            fields["favourite"] = 1 if fields["favourite"] else 0
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self._tx() as c:
            if "folder" in fields:
                self._ensure_folder_conn(c, fields["folder"])
            cur = c.execute(
                f"UPDATE files SET {assignments} WHERE message_id = ?",
                [*fields.values(), int(message_id)],
            )
            return cur.rowcount > 0

    def _select_files(self, where: str = "1=1", params: Iterable = (), order: str = "message_id") -> list[dict]:
        rows = self._query(f"SELECT * FROM files WHERE {where} ORDER BY {order}", params)
        return [_row_to_dict(r) for r in rows]

    def list_files(self, folder: str, sort: str = "newest") -> list[dict]:
        order = {
            "newest": "stored_at DESC, message_id DESC",
            "oldest": "stored_at ASC, message_id ASC",
            "alpha": "lower(filename) ASC, message_id ASC",
            "size": "COALESCE(file_size, 0) DESC, message_id DESC",
            "modified": "COALESCE(modified_at, stored_at) DESC, message_id DESC",
        }.get(sort)
        if order is None:
            raise ValueError(f"Unknown sort order: {sort}")
        return self._select_files(
            "folder = ? AND deleted_at IS NULL", (normalize_path(folder),), order
        )

    def all_files(self, include_trashed: bool = False) -> list[dict]:
        if include_trashed:
            return self._select_files()
        return self._select_files("deleted_at IS NULL")

    def search(
        self,
        query: str,
        folder: str | None = None,
        file_type: str | None = None,
        since: str | None = None,
    ) -> list[dict]:
        q = (query or "").strip().lower().lstrip("#")
        where, args = ["deleted_at IS NULL"], []
        if q and self._fts and len(q) >= 3 and "\x00" not in q:
            where.append("message_id IN (SELECT rowid FROM files_fts WHERE files_fts MATCH ?)")
            args.append('"' + q.replace('"', '""') + '"')
        elif q:  # one or two characters are too short for the trigram index
            where.append("instr(fold(filename || ' ' || COALESCE(tags, '') || ' ' || COALESCE(note, '')), ?) > 0")
            args.append(q)
        if q:  # also match the text inside documents
            where[-1] = f"({where[-1]} OR message_id IN (SELECT message_id FROM doc_text WHERE instr(body, ?) > 0))"
            args.append(q)
        if folder is not None:
            path = normalize_path(folder)
            where.append(_folder_prefix_clause())
            args += [path, len(path) + 1, path + "/"]
        if file_type is not None:
            where.append("type = ?")
            args.append(file_type)
        if since is not None:
            where.append("COALESCE(stored_at, '') >= ?")
            args.append(since)
        return self._select_files(" AND ".join(where), args, "COALESCE(stored_at, '') DESC, message_id ASC")

    def stored_between(self, start: str, end: str) -> list[dict]:
        """Live files stored in [start, end), newest first. Bounds are IST timestamps."""
        return self._select_files(
            "deleted_at IS NULL AND stored_at >= ? AND stored_at < ?",
            (start, end), order="stored_at DESC, message_id DESC",
        )

    def stored_months(self) -> list[tuple[str, int]]:
        """(YYYY-MM, live file count) for each month that has files, newest first."""
        rows = self._query(
            "SELECT substr(stored_at, 1, 7) AS month, COUNT(*) AS n FROM files "
            "WHERE deleted_at IS NULL AND stored_at IS NOT NULL "
            "GROUP BY month ORDER BY month DESC"
        )
        return [(r["month"], r["n"]) for r in rows]

    def recent(self, n: int) -> list[dict]:
        return self._select_files(
            "deleted_at IS NULL AND stored_at IS NOT NULL",
            (),
            "stored_at DESC, message_id DESC",
        )[:n]

    def favourites(self) -> list[dict]:
        return self._select_files(
            "favourite = 1 AND deleted_at IS NULL", (), "stored_at DESC, message_id DESC"
        )

    def find_duplicates(self, file_unique_id: str | None) -> list[dict]:
        if not file_unique_id:
            return []
        return self._select_files(
            "file_unique_id = ? AND deleted_at IS NULL", (file_unique_id,)
        )

    def hard_delete_file(self, message_id: int) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM files WHERE message_id = ?", (int(message_id),))
            c.execute("DELETE FROM file_parts WHERE message_id = ?", (int(message_id),))

    def get_parts(self, message_id: int) -> list[tuple[int, int]]:
        """(Telegram message ID, size) of each part, in order. Empty for an ordinary file."""
        rows = self._query("SELECT part_id, size FROM file_parts WHERE message_id = ? ORDER BY idx",
                           (int(message_id),))
        return [(r["part_id"], r["size"]) for r in rows]

    def set_parts(self, message_id: int, parts: list[tuple[int, int]]) -> None:
        with self._tx() as c:
            c.executemany("INSERT OR REPLACE INTO file_parts VALUES (?, ?, ?, ?)",
                          [(int(message_id), i, part, size) for i, (part, size) in enumerate(parts)])

    def move_files(self, message_ids: list[int], dest: str) -> int:
        dest = normalize_path(dest)
        if not message_ids:
            return 0
        placeholders = ", ".join("?" for _ in message_ids)
        with self._tx() as c:
            self._ensure_folder_conn(c, dest)
            cur = c.execute(
                f"UPDATE files SET folder = ? WHERE deleted_at IS NULL AND message_id IN ({placeholders})",
                [dest, *[int(m) for m in message_ids]],
            )
            return cur.rowcount

    def trash_file(self, message_id: int) -> None:
        now = now_ist_iso()
        with self._tx() as c:
            c.execute(
                """UPDATE files SET deleted_at = ?, trash_origin = folder
                   WHERE message_id = ? AND deleted_at IS NULL""",
                (now, int(message_id)),
            )

    def restore_file(self, message_id: int) -> bool:
        item = self.get_file(message_id)
        if not item or not item["deleted_at"]:
            return False
        origin = normalize_path(item["trash_origin"] or item["folder"])
        with self._tx() as c:
            self._ensure_folder_conn(c, origin)
            c.execute(
                """UPDATE files SET folder = ?, deleted_at = NULL, trash_origin = NULL
                   WHERE message_id = ?""",
                (origin, int(message_id)),
            )
        return True

    def list_trash(self) -> list[dict]:
        return self._select_files("deleted_at IS NOT NULL", (), "deleted_at DESC, message_id DESC")

    def expired_trash(self, older_than_days: int) -> list[int]:
        """IDs of files that have been in Trash longer than this."""
        cutoff = (datetime.now(IST) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        rows = self._query("SELECT message_id FROM files WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))
        return [r["message_id"] for r in rows]

    def name_taken(self, folder: str, name: str, except_id: int) -> bool:
        return bool(self._query(
            "SELECT 1 FROM files WHERE folder = ? AND filename = ? AND message_id != ? AND deleted_at IS NULL",
            (normalize_path(folder), name, int(except_id))))

    def shared_content_ids(self) -> set[int]:
        """Files whose Telegram content is stored more than once."""
        rows = self._query(
            "SELECT message_id FROM files WHERE deleted_at IS NULL AND file_unique_id IN ("
            "SELECT file_unique_id FROM files WHERE deleted_at IS NULL AND file_unique_id != ''"
            " GROUP BY file_unique_id HAVING COUNT(*) > 1)")
        return {r["message_id"] for r in rows}

    def purge_trash(self, older_than_days: int = 30) -> list[int]:
        cutoff = (datetime.now(IST) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        with self._tx() as c:
            rows = c.execute(
                "SELECT message_id FROM files WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                (cutoff,),
            ).fetchall()
            ids = [r["message_id"] for r in rows]
            c.execute(
                "DELETE FROM files WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,)
            )
        return ids

    def unique_name(self, folder: str, file_type: str, base_name: str) -> str:
        folder = normalize_path(folder)
        existing = {
            f["filename"]
            for f in self._select_files("folder = ? AND type = ? AND deleted_at IS NULL", (folder, file_type))
        }
        if base_name not in existing:
            return base_name
        n = 1
        while f"{base_name} ({n})" in existing:
            n += 1
        return f"{base_name} ({n})"

    # ------------------------------------------------------------------
    # aggregates
    # ------------------------------------------------------------------

    def direct_file_count(self, path: str) -> int:
        rows = self._query(
            "SELECT COUNT(*) AS n FROM files WHERE folder = ? AND deleted_at IS NULL",
            (normalize_path(path),),
        )
        return rows[0]["n"]

    def tree_file_count(self, path: str) -> int:
        path = normalize_path(path)
        rows = self._query(
            f"SELECT COUNT(*) AS n FROM files WHERE deleted_at IS NULL AND {_folder_prefix_clause()}",
            (path, len(path) + 1, path + "/"),
        )
        return rows[0]["n"]

    def tree_size(self, path: str) -> int:
        return sum((f["file_size"] or 0) for f in self._tree_live_files(path))

    def child_totals(self, path: str) -> dict[str, tuple[int, int]]:
        """Count and size of live files under each direct subfolder of ``path``.

        One query for the whole folder, instead of two per subfolder.
        Keys are normalised child paths, such as ``Root/Photos``.
        """
        path = normalize_path(path)
        rows = self._query(
            "SELECT folder, COALESCE(file_size, 0) AS size FROM files "
            f"WHERE deleted_at IS NULL AND {_folder_prefix_clause()}",
            (path, len(path) + 1, path + "/"),
        )
        totals: dict[str, tuple[int, int]] = {}
        for row in rows:
            folder = row["folder"]
            if folder == path or len(folder) <= len(path) + 1:
                continue  # a file directly in this folder, not in a subfolder
            child = normalize_path(f"{path}/{folder[len(path) + 1:].split('/', 1)[0]}")
            count, size = totals.get(child, (0, 0))
            totals[child] = (count + 1, size + row["size"])
        return totals

    def type_sizes(self, path: str) -> dict[str, int]:
        sizes: dict[str, int] = {}
        for f in self._tree_live_files(path):
            sizes[f["type"]] = sizes.get(f["type"], 0) + (f["file_size"] or 0)
        return sizes

    def _tree_live_files(self, path: str) -> list[dict]:
        path = normalize_path(path)
        return self._select_files(
            f"deleted_at IS NULL AND {_folder_prefix_clause()}",
            (path, len(path) + 1, path + "/"),
        )

    def totals(self) -> tuple[int, int]:
        rows = self._query(
            """SELECT COUNT(*) AS n, COALESCE(SUM(file_size), 0) AS total
               FROM files WHERE deleted_at IS NULL"""
        )
        return rows[0]["n"], rows[0]["total"]

    # ------------------------------------------------------------------
    # share links
    # ------------------------------------------------------------------

    def get_or_create_share_token(self, message_id: int, ttl_hours: int | None = None) -> str:
        item = self.get_file(message_id)
        if item is None:
            raise KeyError(message_id)
        now = now_ist_iso()
        token = item["share_token"]
        if token and (not item["share_expires_at"] or item["share_expires_at"] > now):
            return token
        expires = None
        if ttl_hours is not None:
            expires = (datetime.now(IST) + timedelta(hours=ttl_hours)).isoformat(timespec="seconds")
        with self._tx() as c:
            while True:
                token = secrets.token_urlsafe(16)
                clash = c.execute("SELECT 1 FROM files WHERE share_token = ?", (token,)).fetchone()
                if not clash:
                    break
            c.execute(
                "UPDATE files SET share_token = ?, share_expires_at = ? WHERE message_id = ?",
                (token, expires, int(message_id)),
            )
        return token

    def record_open(self, message_id: int) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO opened VALUES (?, ?)", (message_id, now_ist_iso()))

    def recently_opened(self, limit: int = 30) -> list[dict]:
        rows = self._query("SELECT message_id FROM opened ORDER BY at DESC, rowid DESC LIMIT ?", (limit,))
        found = (self.get_file(r["message_id"]) for r in rows)
        return [f for f in found if f and not f.get("deleted_at")]

    def _log_ended(self, label: str) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO ended_shares VALUES (?, ?)", (label, now_ist_iso()))

    def log_upload(self, name: str, folder: str, size: int | None, status: str,
                   note: str | None = None, message_id: int | None = None) -> None:
        """Record one upload outcome: stored, duplicate or failed. Keeps the newest 500."""
        with self._tx() as c:
            c.execute("INSERT INTO upload_log (name, folder, size, status, note, message_id, at) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (name, folder, size, status, note, message_id, now_ist_iso()))
            c.execute("DELETE FROM upload_log WHERE id <= (SELECT MAX(id) FROM upload_log) - 500")

    def upload_log(self, limit: int = 100) -> list[dict]:
        rows = self._query("SELECT * FROM upload_log ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def ended_shares(self) -> list[dict]:
        rows = self._query("SELECT label, at FROM ended_shares ORDER BY rowid DESC LIMIT 50")
        return [dict(r) for r in rows]

    def revoke_share_token(self, message_id: int) -> None:
        rec = self.get_file(message_id)
        if rec and rec.get("share_token"):
            self._log_ended(rec["filename"])
        with self._tx() as c:
            c.execute(
                "UPDATE files SET share_token = NULL, share_expires_at = NULL, share_once = NULL "
                "WHERE message_id = ?",
                (int(message_id),),
            )

    def set_doc_text(self, message_id: int, body: str) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO doc_text VALUES (?, ?)", (message_id, body.lower()))

    def indexed_ids(self) -> set[int]:
        return {r[0] for r in self._query("SELECT message_id FROM doc_text")}

    def set_link_password(self, token: str, hashed: str) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO link_options VALUES (?, ?, 0)", (token, hashed))

    def link_info(self, token: str) -> tuple[str | None, int]:
        rows = self._query("SELECT password, opens FROM link_options WHERE token = ?", (token,))
        return (rows[0][0], rows[0][1]) if rows else (None, 0)

    def count_open(self, token: str) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO link_options VALUES (?, NULL, 1) "
                      "ON CONFLICT(token) DO UPDATE SET opens = opens + 1", (token,))

    def find_by_share_token(self, token: str) -> dict | None:
        if not token:
            return None
        now = now_ist_iso()
        rows = self._query(
            """SELECT * FROM files WHERE share_token = ? AND deleted_at IS NULL
               AND (share_expires_at IS NULL OR share_expires_at > ?)""",
            (token, now),
        )
        return _row_to_dict(rows[0]) if rows else None

    def create_share(self, message_id: int, ttl_hours: int, once: bool = False) -> str:
        """Replace any existing link for this file with a new one."""
        self.revoke_share_token(message_id)
        token = self.get_or_create_share_token(message_id, ttl_hours)
        self.update_file(message_id, share_once=1 if once else 0)
        return token

    def create_folder_share(self, path: str, ttl_hours: int, once: bool = False) -> str:
        expires = (datetime.now(IST) + timedelta(hours=ttl_hours)).isoformat(timespec="seconds")
        token = secrets.token_urlsafe(16)
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO folder_shares VALUES (?, ?, ?, ?)",
                      (normalize_path(path), token, expires, int(once)))
        return token

    def get_folder_share(self, path: str) -> dict | None:
        rows = self._query("SELECT * FROM folder_shares WHERE path = ? AND expires_at > ?",
                           (normalize_path(path), now_ist_iso()))
        return dict(rows[0]) if rows else None

    def find_folder_share(self, token: str) -> dict | None:
        rows = self._query("SELECT * FROM folder_shares WHERE token = ? AND expires_at > ?",
                           (token, now_ist_iso()))
        return dict(rows[0]) if rows else None

    def revoke_folder_share(self, path: str) -> None:
        if self._query("SELECT 1 FROM folder_shares WHERE path = ?", (normalize_path(path),)):
            self._log_ended(normalize_path(path))
        with self._tx() as c:
            c.execute("DELETE FROM folder_shares WHERE path = ?", (normalize_path(path),))

    def active_file_shares(self) -> list[dict]:
        """Live files with a share link that has not expired, newest link first."""
        return self._select_files(
            "deleted_at IS NULL AND share_token IS NOT NULL AND "
            "(share_expires_at IS NULL OR share_expires_at > ?)",
            (now_ist_iso(),), "share_expires_at DESC, message_id DESC",
        )

    def active_folder_shares(self) -> list[dict]:
        rows = self._query(
            "SELECT path, expires_at, once, token FROM folder_shares WHERE expires_at > ? ORDER BY path",
            (now_ist_iso(),),
        )
        return [dict(r) for r in rows]

    def expired_shares(self) -> list[dict]:
        now = now_ist_iso()
        rows = self._query(
            "SELECT filename AS label, share_expires_at AS at FROM files "
            "WHERE share_token IS NOT NULL AND share_expires_at <= ? "
            "UNION ALL SELECT path, expires_at FROM folder_shares WHERE expires_at <= ? "
            "ORDER BY at DESC LIMIT 50", (now, now))
        return [dict(r) for r in rows]

    def count_folder_shares(self) -> int:
        rows = self._query("SELECT COUNT(*) AS n FROM folder_shares WHERE expires_at > ?", (now_ist_iso(),))
        return rows[0]["n"]

    def tree_files(self, path: str) -> list[dict]:
        return sorted(self._tree_live_files(path), key=lambda f: (f["folder"], f["filename"].lower()))

    # ------------------------------------------------------------------
    # tags, pins, recent folders, duplicates
    # ------------------------------------------------------------------

    def set_tags(self, message_id: int, tags: list[str]) -> None:
        clean = sorted({t.strip().lstrip("#").lower() for t in tags} - {""})
        self.update_file(message_id, tags=",".join(clean) or None)

    def tag_counts(self) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for row in self._query("SELECT tags FROM files WHERE tags IS NOT NULL AND deleted_at IS NULL"):
            for tag in row["tags"].split(","):
                if tag:
                    counts[tag] = counts.get(tag, 0) + 1
        return sorted(counts.items())

    def files_with_tag(self, tag: str) -> list[dict]:
        return self._select_files(
            "tags IS NOT NULL AND deleted_at IS NULL AND instr(',' || tags || ',', ?) > 0",
            (f",{tag},",), "COALESCE(stored_at, '') DESC, message_id ASC")

    def pins(self) -> list[str]:
        return [r["path"] for r in self._query("SELECT path FROM pins ORDER BY path")]

    def toggle_pin(self, path: str) -> bool:
        path = normalize_path(path)
        with self._tx() as c:
            if c.execute("DELETE FROM pins WHERE path = ?", (path,)).rowcount:
                return False
            c.execute("INSERT INTO pins VALUES (?)", (path,))
            return True

    def touch_folder(self, path: str) -> None:
        path = normalize_path(path)
        if path == ROOT:
            return
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO recent_folders VALUES "
                      "(?, (SELECT COALESCE(MAX(seq), 0) + 1 FROM recent_folders))", (path,))

    def recent_folders(self, limit: int = 3) -> list[str]:
        rows = self._query("SELECT path FROM recent_folders ORDER BY seq DESC LIMIT ?", (limit,))
        return [r["path"] for r in rows]

    def duplicate_groups(self) -> list[list[dict]]:
        """Live copies of the same file. The one to keep comes first."""
        groups: dict[str, list[dict]] = {}
        for f in self.all_files():
            if f.get("file_unique_id"):
                groups.setdefault(f["file_unique_id"], []).append(f)

        def keep_order(f: dict):
            return (not f["favourite"], not f.get("share_token"), not (f.get("tags") or f.get("note")),
                    f["stored_at"] or "", f["message_id"])

        return [sorted(g, key=keep_order) for g in groups.values() if len(g) > 1]

    # ------------------------------------------------------------------
    # size history
    # ------------------------------------------------------------------

    def record_size_snapshot(self, total_bytes: int, file_count: int) -> None:
        day = datetime.now(IST).strftime("%Y-%m-%d")
        with self._tx() as c:
            c.execute(
                """INSERT INTO size_history(day, total_bytes, file_count) VALUES (?, ?, ?)
                   ON CONFLICT(day) DO UPDATE SET
                       total_bytes = excluded.total_bytes,
                       file_count = excluded.file_count""",
                (day, int(total_bytes), int(file_count)),
            )

    def size_history(self, days: int = 30) -> list[tuple[str, int]]:
        rows = self._query(
            "SELECT day, total_bytes FROM size_history ORDER BY day DESC LIMIT ?", (days,)
        )
        return [(r["day"], r["total_bytes"]) for r in reversed(rows)]
