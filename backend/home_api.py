"""
Routes for the Home page and the shared "Make room" plan (see cleanup_plan.py).

All read-only. Removing files still goes through /files/delete (Recycle Bin,
dry run first), /duplicates/delete and /junk/delete.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Callable, Optional

from fastapi import APIRouter, HTTPException

import cleanup_plan as cp
import drives
import work
from database import get_connection
from duplicate_finder import get_duplicate_groups
from safety import user_home
from scanner import get_category_summary, get_latest_session_id, list_drives

router = APIRouter(route_class=work.WorkRoute)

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


def _still_there() -> Callable[[str], bool]:
    """os.path.exists that does not wait for a drive that is not answering:
    nothing on such a drive is suggested."""
    known: dict[str, bool] = {}

    def there(path: str) -> bool:
        work.check()
        volume = drives.volume_of(path)
        if volume not in known:
            known[volume] = drives.answers(volume)
        return known[volume] and os.path.exists(path)
    return there


def compute_plan(session_id: int, item_limit: int = 0) -> dict:
    protected = _protected_paths()
    junk_bytes, junk_count = _junk_totals()
    return cp.build_plan(_scan_rows(session_id), _ctx(protected), _duplicate_extras(session_id),
                         junk_bytes, junk_count, item_limit, exists=_still_there())


@router.get("/cleanup/plan")
def get_plan():
    sid = get_latest_session_id()
    if sid is None:
        return {"has_data": False, "rules": [], "total_bytes": 0, "total_count": 0, "protected_kept": 0}
    plan = compute_plan(sid)
    return {"has_data": True, **plan}


@router.get("/cleanup/rule/{rule_id}")
def get_rule(rule_id: str, limit: int = 500):
    """The files behind one reviewable rule (biggest first). Duplicates and junk have their own pages."""
    if rule_id not in {r[0] for r in cp.RULES}:
        raise HTTPException(404, "Unknown rule")
    sid = get_latest_session_id()
    if sid is None:
        raise HTTPException(404, "Run a scan first")
    limit = max(1, min(limit, 2000))
    plan = compute_plan(sid, limit)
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
@work.reads("Opening Home")
def home():
    """Everything the Home page needs in one call."""
    out = {"drives": list_drives(), "has_data": False}
    sid = get_latest_session_id()
    if sid is not None:
        out.update(_overview(sid))
        out["has_data"] = True
        plan = compute_plan(sid)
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


# ---------------------------------------------------------------------------
# Coming up: reminders and document dates (see content_search/comingup.py)
# ---------------------------------------------------------------------------

from pydantic import BaseModel, Field  # noqa: E402

from content_search import comingup as cu  # noqa: E402


class ReminderRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=1000)
    at: str = Field(..., description="YYYY-MM-DD")
    note: Optional[str] = Field(None, max_length=200)


class DismissRequest(BaseModel):
    path: str
    ts: float
    label: str = Field(..., max_length=60)


def _coming_up(days: int) -> list[dict]:
    import content_search.api as cs
    now = time.time()
    store = cs.service().store
    docs = store.dates_between(cu.start_of_day(now) - cu.OVERDUE_DOC_DAYS * cu.DAY, now + (days + 1) * cu.DAY)
    conn = get_connection()
    try:
        return cu.build_coming_up(docs, cu.list_reminders(conn), cu.dismissed_dates(conn), now, days)
    finally:
        conn.close()


@router.get("/coming-up")
def coming_up(days: int = 90):
    days = max(7, min(days, 365))
    items = _coming_up(days)
    return {"items": items, "summary": cu.summary(items), "days": days}


@router.post("/reminders")
@work.reads()
def add_reminder(req: ReminderRequest):
    from datetime import datetime, timezone
    if not os.path.isabs(req.path) or not os.path.isfile(req.path):
        raise HTTPException(400, "That file was not found")
    try:
        at = datetime.strptime(req.at, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        raise HTTPException(400, "Use a date like 2027-03-31")
    conn = get_connection()
    try:
        rid = cu.add_reminder(conn, req.path, os.path.basename(req.path), at, req.note)
    finally:
        conn.close()
    return {"id": rid}


@router.post("/reminders/{reminder_id}/done")
@work.reads()
def finish_reminder(reminder_id: int):
    conn = get_connection()
    try:
        if not cu.finish_reminder(conn, reminder_id):
            raise HTTPException(404, "Reminder not found")
    finally:
        conn.close()
    return {"done": True}


@router.post("/coming-up/dismiss")
@work.reads()
def dismiss(req: DismissRequest):
    """Hide one document date ("I've renewed it"). The file itself is untouched."""
    conn = get_connection()
    try:
        cu.dismiss_date(conn, req.path, req.ts, req.label)
    finally:
        conn.close()
    return {"dismissed": True}
