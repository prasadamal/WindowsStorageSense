"""
The search index: one SQLite file next to the app's main database
(``%LOCALAPPDATA%\\WindowsStorageSense\\content_index.db``).

Tables:

* ``files``     every file seen in the chosen folders (path, size, date, hash,
                what happened when it was read)
* ``chunks``    passages of text, with page/sheet/slide and offsets
* ``chunks_fts``FTS5 keyword index over the passages (BM25 ranking)
* ``vectors``   one meaning vector per passage (float16 BLOB)
* ``meta``      settings and bookkeeping

Deleting this one file removes everything the feature has stored.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

SCHEMA_VERSION = 1

# Indian scripts write vowel signs as combining marks; FTS5's default
# tokenizer would cut words apart at every one of them ("कि राया"). Declaring
# them token characters keeps Hindi, Malayalam, Tamil... words whole.
_INDIC_MARKS = "".join(chr(c) for c in range(0x0900, 0x0E00)
                       if unicodedata.category(chr(c)) in ("Mn", "Mc")) + "‌‍"
FTS_TOKENIZE = f"unicode61 remove_diacritics 2 tokenchars '{_INDIC_MARKS}'"


def fts5_available() -> bool:
    try:
        c = sqlite3.connect(":memory:")
        c.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        c.close()
        return True
    except sqlite3.OperationalError:
        return False


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.write_lock = threading.RLock()
        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        self._ensure()

    # -- connections -------------------------------------------------------

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Autocommit; multi-statement writes use explicit BEGIN/COMMIT.
        conn = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        """One connection per thread."""
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self.connect()
            self._local.conn = c
            with self.write_lock:
                self._all.append(c)
        return c

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None
            with self.write_lock:
                if c in self._all:
                    self._all.remove(c)

    def close_all(self) -> None:
        """Close every thread's connection (needed before deleting the file on Windows)."""
        with self.write_lock:
            for c in self._all:
                try:
                    c.close()
                except Exception:
                    pass
            self._all.clear()

    def _ensure(self) -> None:
        c = self.conn
        c.executescript(f"""
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS files (
            id          INTEGER PRIMARY KEY,
            path        TEXT NOT NULL UNIQUE,
            name        TEXT NOT NULL,
            folder      TEXT NOT NULL,
            ext         TEXT NOT NULL,
            kind        TEXT NOT NULL,
            size        INTEGER NOT NULL,
            mtime       REAL NOT NULL,
            hash        TEXT,
            status      TEXT NOT NULL,
            note        TEXT,
            chunks      INTEGER NOT NULL DEFAULT 0,
            ocr         INTEGER NOT NULL DEFAULT 0,
            embedded    INTEGER NOT NULL DEFAULT 0,
            indexed_at  REAL NOT NULL,
            seen_run    INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS files_mtime ON files(mtime);
        CREATE INDEX IF NOT EXISTS files_ext ON files(ext);
        CREATE INDEX IF NOT EXISTS files_name ON files(name COLLATE NOCASE);
        CREATE TABLE IF NOT EXISTS chunks (
            id      INTEGER PRIMARY KEY,
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            ord     INTEGER NOT NULL,
            page    INTEGER,
            label   TEXT,
            start   INTEGER NOT NULL,
            "end"   INTEGER NOT NULL,
            text    TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS chunks_file ON chunks(file_id);
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            text, content='chunks', content_rowid='id', tokenize="{FTS_TOKENIZE}");
        CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
            INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
        END;
        CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
            INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
        END;
        CREATE TABLE IF NOT EXISTS file_tags (
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            tag     TEXT NOT NULL,
            kind    TEXT NOT NULL,          -- 'collection' | 'sensitive'
            score   REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (file_id, tag, kind)
        );
        CREATE INDEX IF NOT EXISTS file_tags_tag ON file_tags(kind, tag);
        CREATE TABLE IF NOT EXISTS file_dates (
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            ts      REAL NOT NULL,          -- the date, as a timestamp at 00:00 UTC
            label   TEXT NOT NULL,          -- 'Expires', 'Renewal due'... (never document text)
            PRIMARY KEY (file_id, ts, label)
        );
        CREATE INDEX IF NOT EXISTS file_dates_ts ON file_dates(ts);
        CREATE TABLE IF NOT EXISTS vectors (
            chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
            file_id  INTEGER NOT NULL,
            vec      BLOB NOT NULL
        );
        CREATE INDEX IF NOT EXISTS vectors_file ON vectors(file_id);
        """)
        c.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
        c.commit()

    # -- meta / settings ---------------------------------------------------

    def get_meta(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row[0])
        except (TypeError, ValueError):
            return row[0]

    def set_meta(self, key: str, value) -> None:
        with self.write_lock:
            self.conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))
            self.conn.commit()

    def bump_version(self) -> None:
        """Tell readers (the vector cache) that the index changed."""
        self.set_meta("version", time.time())

    # -- files -------------------------------------------------------------

    def file_row(self, path: str) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM files WHERE path=?", (path,)).fetchone()

    def mark_seen(self, file_id: int, run: int) -> None:
        self.conn.execute("UPDATE files SET seen_run=? WHERE id=?", (run, file_id))

    def touch(self, file_id: int, size: int, mtime: float, run: int) -> None:
        self.conn.execute("UPDATE files SET size=?, mtime=?, seen_run=? WHERE id=?", (size, mtime, run, file_id))

    def upsert_file(self, *, path, name, folder, ext, kind, size, mtime, hash, status, note,
                    chunks, ocr, run, vectors=None, chunk_rows=()) -> int:
        """Replace a file's record and passages in one transaction."""
        c = self.conn
        with self.write_lock:
            try:
                c.execute("BEGIN")
                old = c.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
                if old:
                    c.execute("DELETE FROM chunks WHERE file_id=?", (old[0],))
                    c.execute("""UPDATE files SET name=?, folder=?, ext=?, kind=?, size=?, mtime=?, hash=?,
                                 status=?, note=?, chunks=?, ocr=?, embedded=?, indexed_at=?, seen_run=?
                                 WHERE id=?""",
                              (name, folder, ext, kind, size, mtime, hash, status, note, len(chunk_rows),
                               int(ocr), int(vectors is not None), time.time(), run, old[0]))
                    file_id = old[0]
                else:
                    cur = c.execute("""INSERT INTO files(path, name, folder, ext, kind, size, mtime, hash, status,
                                       note, chunks, ocr, embedded, indexed_at, seen_run)
                                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                    (path, name, folder, ext, kind, size, mtime, hash, status, note,
                                     len(chunk_rows), int(ocr), int(vectors is not None), time.time(), run))
                    file_id = cur.lastrowid
                for i, ch in enumerate(chunk_rows):
                    cur = c.execute("""INSERT INTO chunks(file_id, ord, page, label, start, "end", text)
                                       VALUES (?,?,?,?,?,?,?)""",
                                    (file_id, ch.ordinal, ch.page, ch.label, ch.start, ch.end, ch.text))
                    if vectors is not None:
                        c.execute("INSERT INTO vectors VALUES (?,?,?)",
                                  (cur.lastrowid, file_id, vectors[i].astype(np.float16).tobytes()))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
        return file_id

    def remove_unseen(self, run: int) -> int:
        """Forget files not seen in this run (deleted, moved, now excluded)."""
        with self.write_lock:
            cur = self.conn.execute("DELETE FROM files WHERE seen_run != ?", (run,))
            self.conn.commit()
            return cur.rowcount

    def remove_paths_under(self, folder: str) -> int:
        import safety
        prefix = folder.rstrip("\\/")
        with self.write_lock:
            rows = self.conn.execute("SELECT id, path FROM files").fetchall()
            norm_prefix = safety.normalize(prefix)
            ids = [r[0] for r in rows
                   if safety.normalize(r[1]) == norm_prefix or safety.normalize(r[1]).startswith(norm_prefix + "\\")]
            self.conn.executemany("DELETE FROM files WHERE id=?", [(i,) for i in ids])
            self.conn.commit()
            return len(ids)

    def clear_vectors(self) -> None:
        with self.write_lock:
            self.conn.execute("DELETE FROM vectors")
            self.conn.execute("UPDATE files SET embedded=0")
            self.conn.commit()

    def missing_vector_files(self, limit: int = 500) -> list[int]:
        return [r[0] for r in self.conn.execute(
            "SELECT id FROM files WHERE embedded=0 AND chunks>0 LIMIT ?", (limit,))]

    def add_vectors(self, file_id: int, chunk_ids: list[int], vectors: np.ndarray) -> None:
        with self.write_lock:
            c = self.conn
            c.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?,?)",
                          [(cid, file_id, vectors[i].astype(np.float16).tobytes()) for i, cid in enumerate(chunk_ids)])
            c.execute("UPDATE files SET embedded=1 WHERE id=?", (file_id,))
            c.commit()

    # -- smart collections -------------------------------------------------

    def set_tags(self, file_id: int, collections, sensitive) -> None:
        """Replace a file's collection and sensitive-kind tags (kinds only, never the numbers)."""
        with self.write_lock:
            c = self.conn
            c.execute("DELETE FROM file_tags WHERE file_id=?", (file_id,))
            c.executemany("INSERT INTO file_tags VALUES (?,?,?,?)",
                          [(file_id, n, "collection", sc) for n, sc in collections]
                          + [(file_id, k, "sensitive", 0) for k in sensitive])

    def set_dates(self, file_id: int, dates) -> None:
        """Replace a file's found dates: [(timestamp, label)]."""
        with self.write_lock:
            self.conn.execute("DELETE FROM file_dates WHERE file_id=?", (file_id,))
            self.conn.executemany("INSERT OR IGNORE INTO file_dates VALUES (?,?,?)",
                                  [(file_id, ts, label) for ts, label in dates])

    def dates_between(self, lo: float, hi: float) -> list[dict]:
        """Document dates in [lo, hi] with their file and collections."""
        rows = self.conn.execute(
            """SELECT d.ts, d.label, f.id AS file_id, f.path, f.name,
                      (SELECT group_concat(tag, '|') FROM file_tags t
                       WHERE t.file_id = f.id AND t.kind='collection') AS collections
               FROM file_dates d JOIN files f ON f.id = d.file_id
               WHERE d.ts BETWEEN ? AND ? ORDER BY d.ts""", (lo, hi)).fetchall()
        return [{**dict(r), "collections": (r["collections"] or "").split("|") if r["collections"] else []}
                for r in rows]

    def collection_counts(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self.conn.execute(
            "SELECT tag, COUNT(*) FROM file_tags WHERE kind='collection' GROUP BY tag")}

    def sensitive_counts(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self.conn.execute(
            "SELECT tag, COUNT(*) FROM file_tags WHERE kind='sensitive' GROUP BY tag")}

    def clear_tags(self) -> None:
        with self.write_lock:
            self.conn.execute("DELETE FROM file_tags")

    # -- stats -------------------------------------------------------------

    def stats(self) -> dict:
        c = self.conn
        row = c.execute("""SELECT COUNT(*), COALESCE(SUM(chunks),0), COALESCE(SUM(chunks>0),0),
                                  COALESCE(SUM(ocr),0) FROM files""").fetchone()
        vecs = c.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
        by_status = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM files GROUP BY status")}
        try:
            size = self.path.stat().st_size
            for extra in ("-wal", "-shm"):
                p = self.path.with_name(self.path.name + extra)
                if p.exists():
                    size += p.stat().st_size
        except OSError:
            size = 0
        return {"files": row[0], "passages": row[1], "files_with_text": row[2], "ocr_files": row[3],
                "vectors": vecs, "by_status": by_status, "index_bytes": size}


def delete_index_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        p = Path(str(path) + suffix)
        try:
            p.unlink()
        except FileNotFoundError:
            pass
