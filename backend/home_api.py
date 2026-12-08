"""
Routes for the Home page and the shared "Make room" plan (see cleanup_plan.py).

All read-only. Removing files still goes through /files/delete (Recycle Bin,
dry run first), /duplicates/delete and /junk/delete.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool

import cleanup_plan as cp
from database import get_connection
from duplicate_finder import get_duplicate_groups
from safety import user_home
from scanner import get_category_summary, get_latest_session_id, list_drives

router = APIRouter()

_junk_cache: dict = {"at": 0.0, "value": (0, 0)}
_junk_lock = threading.Lock()

# Scan categories shown as Library tiles, in this order, with friendly names.
LIBRARY_TILES = (("Images", "Photos & images", "🖼️"), ("Movies", "Videos", "🎞️"), ("Music", "Music", "🎵"),
                 ("Documents", "Documents", "📄"), ("Archives", "Archives", "🗜️"),
                 ("Applications", "Programs", "🧩"), ("Games", "Games", "🎮"), ("Other", "Everything else", "📦"))


def _junk_totals() -> tuple[int, int]:
    """(bytes, files) of cleanable junk. Cached for a minute: listing junk walks several folders."""
    with _junk_lock:
        if time.time() - _junk_cache["at"] < 60:
            return _junk_cache["value"]
    try:
        from junk_cleaner import list_junk
        cats = [c for c in list_junk() if c.get("can_clean")]
        value = (sum(c.get("size_bytes", 0) for c in cats), sum(len(c.get("paths", [])) for c in cats))
    except Exception:
        value = (0, 0)
    with _junk_lock:
        _junk_cache.update(at=time.time(), value=value)
    return value


def _protected_paths() -> list[str]:
    """Files the search index sorted into protected collections or flagged as holding sensitive numbers."""
    try:
        import content_search.api as cs
        store = cs.service().store
        marks = ",".join("?" * len(cp.PROTECTED_COLLECTIONS))
        rows = store.conn.execute(
            f"""SELECT DISTINCT f.path FROM files f JOIN file_tags t ON t.file_id = f.id
                WHERE (t.kind='collection' AND t.tag IN ({marks})) OR t.kind='sensitive'""",
            cp.PROTECTED_COLLECTIONS).fetchall()
        return [r[0] for r in rows]
    except Exception:
        return []


def _scan_rows(session_id: int) -> list[dict]:
    conn = get_connection()
    try:
        return [dict(r) for r in conn.execute(
            """SELECT path, name, extension, size_bytes, last_accessed, last_modified, is_symlink
               FROM files WHERE session_id=?""", (session_id,))]
    finally:
        conn.close()


def _duplicate_extras(session_id: int) -> list[dict]:
    extras = []
    for g in get_duplicate_groups(session_id):
        extras += [f for f in g["files"] if not f["is_original"]]
    return extras


def _ctx(protected: list[str]) -> cp.Ctx:
    return cp.make_ctx(time.time(), user_home(), protected, os.environ.get("OneDrive"))


def compute_plan(session_id: int, item_limit: int = 0) -> dict:
    protected = _protected_paths()
    junk_bytes, junk_count = _junk_totals()
    return cp.build_plan(_scan_rows(session_id), _ctx(protected), _duplicate_extras(session_id),
                         junk_bytes, junk_count, item_limit, exists=os.path.exists)


@router.get("/cleanup/plan")
async def get_plan():
    sid = get_latest_session_id()
    if sid is None:
        return {"has_data": False, "rules": [], "total_bytes": 0, "total_count": 0, "protected_kept": 0}
    plan = await run_in_threadpool(compute_plan, sid)
    return {"has_data": True, **plan}


@router.get("/cleanup/rule/{rule_id}")
async def get_rule(rule_id: str, limit: int = 500):
    """The files behind one reviewable rule (biggest first). Duplicates and junk have their own pages."""
    if rule_id not in {r[0] for r in cp.RULES}:
        raise HTTPException(404, "Unknown rule")
    sid = get_latest_session_id()
    if sid is None:
        raise HTTPException(404, "Run a scan first")
    limit = max(1, min(limit, 2000))
    plan = await run_in_threadpool(compute_plan, sid, limit)
    rule = next((r for r in plan["rules"] if r["id"] == rule_id), None)
    base = next(r for r in cp.RULES if r[0] == rule_id)
    return rule or {"id": rule_id, "title": base[1], "emoji": base[2], "rule": base[3], "action": "paths",
                    "count": 0, "bytes": 0, "items": []}


def _overview(session_id: int) -> dict:
    conn = get_connection()
    try:
        sess = conn.execute("SELECT finished_at FROM scan_sessions WHERE id=?", (session_id,)).fetchone()
        home = user_home().replace("\\", "/").rstrip("/")
        like = home + "/%"
        appdata_like = home + "/AppData/%"      # only this profile's own AppData is skipped
        recents = [dict(r) for r in conn.execute(
            """SELECT path, name, size_bytes, last_modified FROM files
               WHERE session_id=? AND is_symlink=0 AND replace(path, '\\', '/') LIKE ?
                 AND replace(path, '\\', '/') NOT LIKE ? AND last_modified IS NOT NULL
               ORDER BY last_modified DESC LIMIT 6""", (session_id, like, appdata_like))]
        thumbs = [r[0] for r in conn.execute(
            """SELECT path FROM files WHERE session_id=? AND category='Images' AND is_symlink=0
                 AND extension IN ('.jpg','.jpeg','.png','.webp','.gif','.heic')
                 AND replace(path, '\\', '/') LIKE ? AND replace(path, '\\', '/') NOT LIKE ?
               ORDER BY last_modified DESC LIMIT 3""", (session_id, like, appdata_like))]
    finally:
        conn.close()
    cats = {c["category"]: c for c in get_category_summary(session_id)}
    total_bytes = sum(c["total_bytes"] or 0 for c in cats.values())
    total_files = sum(c["file_count"] or 0 for c in cats.values())
    library = []
    for key, label, emoji in LIBRARY_TILES:
        c = cats.get(key)
        if c and c["file_count"]:
            library.append({"key": key, "label": label, "emoji": emoji, "count": c["file_count"],
                            "bytes": c["total_bytes"] or 0,
                            "share": (c["total_bytes"] or 0) / total_bytes if total_bytes else 0})
    return {"scanned_at": sess["finished_at"] if sess else None, "total_files": total_files,
            "total_bytes": total_bytes, "library": library, "recents": recents, "thumbs": thumbs}


@router.get("/home")
async def home():
    """Everything the Home page needs in one call."""
    drives = await run_in_threadpool(list_drives)
    out = {"drives": drives, "has_data": False}
    sid = get_latest_session_id()
    if sid is not None:
        out.update(await run_in_threadpool(_overview, sid))
        out["has_data"] = True
        plan = await run_in_threadpool(compute_plan, sid)
        out["cleanup"] = plan
    try:
        import content_search.api as cs
        store = cs.service().store
        counts = store.collection_counts()
        out["search"] = {"indexed_files": store.stats()["files"],
                         "collections": [{"name": k, "count": v} for k, v in
                                         sorted(counts.items(), key=lambda kv: -kv[1])],
                         "sensitive": store.sensitive_counts()}
    except Exception:
        out["search"] = {"indexed_files": 0, "collections": [], "sensitive": {}}
    return out
