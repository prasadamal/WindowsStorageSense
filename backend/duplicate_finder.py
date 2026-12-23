"""
Three-stage duplicate file finder.

Stage 1: group files by size (eliminates >99% of comparisons).
Stage 2: compare a partial hash of the first 64 KB.
Stage 3: full content hash for the remaining candidates.

Safety:
* Filename similarity is NEVER used as a deletion criterion.
* ``delete_duplicates`` re-hashes every file before removing it, and refuses
  to remove the last verified copy in a group.
"""

from __future__ import annotations

import hashlib
import os
import threading
from typing import Optional

import work
from database import get_connection
from safety import enforce_extended_path
from trash import trash_paths

PARTIAL_HASH_BYTES = 65536  # 64 KB

_state_lock = threading.Lock()
_scan_state: dict[int, str] = {}  # session_id -> "running" | "complete" | "error: ..."


def _partial_hash(path: str) -> Optional[str]:
    try:
        with open(enforce_extended_path(path), "rb") as f:
            data = f.read(PARTIAL_HASH_BYTES)
        return hashlib.md5(data).hexdigest()
    except OSError:
        return None


def _full_hash(path: str) -> Optional[str]:
    try:
        h = hashlib.md5()
        with open(enforce_extended_path(path), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                work.check()
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def scan_status(session_id: int) -> str:
    with _state_lock:
        return _scan_state.get(session_id, "idle")


def run_duplicate_scan(session_id: int) -> None:
    """Background entry point: records progress so the UI knows when it is done."""
    with _state_lock:
        if _scan_state.get(session_id) == "running":
            return
        _scan_state[session_id] = "running"
    try:
        find_duplicates(session_id)
        state = "complete"
    except Exception as exc:  # pragma: no cover - logged for the UI
        state = f"error: {exc}"
    with _state_lock:
        _scan_state[session_id] = state


def _clear_groups(conn, session_id: int) -> None:
    conn.execute(
        "DELETE FROM duplicate_files WHERE group_id IN "
        "(SELECT id FROM duplicate_groups WHERE session_id=?)",
        (session_id,),
    )
    conn.execute("DELETE FROM duplicate_groups WHERE session_id=?", (session_id,))


def find_duplicates(session_id: int) -> list[dict]:
    """Detect exact duplicates among the files of a scan session.

    Previous results for the session are replaced, not appended to.
    """
    conn = get_connection()
    try:
        _clear_groups(conn, session_id)
        conn.commit()

        size_groups = conn.execute(
            """
            SELECT size_bytes, COUNT(*) AS cnt
            FROM files
            WHERE session_id=? AND is_symlink=0 AND size_bytes > 0
            GROUP BY size_bytes
            HAVING cnt > 1
            """,
            (session_id,),
        ).fetchall()

        result_groups: list[dict] = []

        for sg in size_groups:
            file_rows = conn.execute(
                """
                SELECT id, path, size_bytes, last_modified
                FROM files
                WHERE session_id=? AND is_symlink=0 AND size_bytes=?
                """,
                (session_id, sg["size_bytes"]),
            ).fetchall()

            partial_buckets: dict[str, list] = {}
            for row in file_rows:
                ph = _partial_hash(row["path"])
                if ph:
                    partial_buckets.setdefault(ph, []).append(row)

            for partial_h, candidates in partial_buckets.items():
                if len(candidates) < 2:
                    continue
                full_buckets: dict[str, list] = {}
                for row in candidates:
                    fh = _full_hash(row["path"])
                    if fh:
                        full_buckets.setdefault(fh, []).append(row)
                # Written only after all the reading: writing locks the database, and
                # reading a few big films first would keep the rest of the app out.
                conn.executemany(
                    "UPDATE files SET partial_hash=?, full_hash=? WHERE id=?",
                    [(partial_h, fh, row["id"]) for fh, rows in full_buckets.items() for row in rows],
                )
                conn.commit()

                for full_h, dupes in full_buckets.items():
                    if len(dupes) < 2:
                        continue
                    wasted = sg["size_bytes"] * (len(dupes) - 1)
                    cur = conn.execute(
                        "INSERT INTO duplicate_groups(session_id, full_hash, file_count, total_wasted_bytes) "
                        "VALUES(?,?,?,?)",
                        (session_id, full_h, len(dupes), wasted),
                    )
                    group_id = cur.lastrowid
                    # The oldest copy is treated as the original.
                    ordered = sorted(dupes, key=lambda r: (r["last_modified"] or "", r["path"]))
                    for idx, d in enumerate(ordered):
                        conn.execute(
                            "INSERT INTO duplicate_files(group_id, file_id, is_original) VALUES(?,?,?)",
                            (group_id, d["id"], 1 if idx == 0 else 0),
                        )
                    conn.commit()
                    result_groups.append({
                        "group_id": group_id,
                        "full_hash": full_h,
                        "file_count": len(dupes),
                        "wasted_bytes": wasted,
                        "size_bytes": sg["size_bytes"],
                        "files": [
                            {"id": d["id"], "path": d["path"], "is_original": idx == 0}
                            for idx, d in enumerate(ordered)
                        ],
                    })
        return result_groups
    finally:
        conn.close()


def get_duplicate_groups(session_id: int) -> list[dict]:
    """Load persisted duplicate groups from the DB."""
    conn = get_connection()
    try:
        groups = conn.execute(
            "SELECT * FROM duplicate_groups WHERE session_id=? ORDER BY total_wasted_bytes DESC",
            (session_id,),
        ).fetchall()
        result = []
        for g in groups:
            files = conn.execute(
                """
                SELECT df.is_original, f.path, f.name, f.size_bytes, f.last_accessed, f.last_modified
                FROM duplicate_files df
                JOIN files f ON df.file_id = f.id
                WHERE df.group_id=?
                ORDER BY df.is_original DESC, f.path
                """,
                (g["id"],),
            ).fetchall()
            result.append({
                "group_id": g["id"],
                "full_hash": g["full_hash"],
                "file_count": g["file_count"],
                "wasted_bytes": g["total_wasted_bytes"],
                "files": [dict(f) for f in files],
            })
        return result
    finally:
        conn.close()


def _matches(path: str, size: int, full_hash: str) -> bool:
    try:
        if os.path.getsize(enforce_extended_path(path)) != size:
            return False
    except OSError:
        return False
    return _full_hash(path) == full_hash


def delete_duplicates(group_id: int, paths: list[str], dry_run: bool = False) -> dict:
    """Recycle the chosen copies of one duplicate group.

    * Only files that belong to the group are touched.
    * Every file is re-hashed first; one that changed since the scan is skipped.
    * At least one verified copy that is not being deleted must remain, or
      nothing is deleted at all.
    """
    conn = get_connection()
    try:
        group = conn.execute(
            "SELECT * FROM duplicate_groups WHERE id=?", (group_id,)
        ).fetchone()
        if not group:
            return {"error": "Duplicate group not found. Run the duplicate scan again."}
        members = conn.execute(
            """
            SELECT df.id AS df_id, f.path, f.size_bytes
            FROM duplicate_files df JOIN files f ON df.file_id = f.id
            WHERE df.group_id=?
            """,
            (group_id,),
        ).fetchall()
    finally:
        conn.close()

    full_hash = group["full_hash"]
    member_paths = {m["path"]: m for m in members}
    requested = list(dict.fromkeys(paths))
    skipped: list[str] = []

    to_check = []
    for p in requested:
        if p not in member_paths:
            skipped.append(f"{p}: not part of this duplicate group")
        else:
            to_check.append(p)

    keepers = [m["path"] for m in members if m["path"] not in to_check]
    verified_keeper = next(
        (k for k in keepers if _matches(k, member_paths[k]["size_bytes"], full_hash)), None
    )
    if verified_keeper is None:
        return {
            "dry_run": dry_run, "deleted": 0, "paths": [], "bytes": 0,
            "skipped": skipped + [f"{p}: refusing to remove every copy of this file" for p in to_check],
            "errors": [], "kept": None,
        }

    verified = []
    for p in to_check:
        if work.stopping():             # nothing has been removed yet
            return {"dry_run": dry_run, "deleted": 0, "paths": [], "bytes": 0,
                    "skipped": skipped + [work.left_message(len(to_check))], "errors": [], "kept": verified_keeper}
        if _matches(p, member_paths[p]["size_bytes"], full_hash):
            verified.append(p)
        else:
            skipped.append(f"{p}: changed or missing since the scan, so it is no longer a confirmed duplicate")

    result = trash_paths(verified, dry_run=dry_run)

    if not dry_run and result["paths"]:
        conn = get_connection()
        try:
            for p in result["paths"]:
                conn.execute("DELETE FROM duplicate_files WHERE id=?", (member_paths[p]["df_id"],))
            remaining = len(members) - len(result["paths"])
            if remaining < 2:
                conn.execute("DELETE FROM duplicate_files WHERE group_id=?", (group_id,))
                conn.execute("DELETE FROM duplicate_groups WHERE id=?", (group_id,))
            else:
                size = members[0]["size_bytes"]
                conn.execute(
                    "UPDATE duplicate_groups SET file_count=?, total_wasted_bytes=? WHERE id=?",
                    (remaining, size * (remaining - 1), group_id),
                )
            conn.commit()
        finally:
            conn.close()

    return {
        "dry_run": dry_run,
        "deleted": result["count"],
        "paths": result["paths"],
        "bytes": result["bytes"],
        "skipped": skipped + result["skipped"],
        "errors": result["errors"],
        "kept": verified_keeper,
    }
