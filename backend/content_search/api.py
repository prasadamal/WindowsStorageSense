"""
HTTP routes under /search/*. All of them sit behind the app's per-launch token
middleware like every other route.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import work

from . import collections as colls, embedder as emb_mod, provenance
from .indexer import SearchService
from .search import fast_name_search, run_query
from .store import fts5_available

router = APIRouter(prefix="/search", route_class=work.WorkRoute)
log = logging.getLogger("storageSense.search")

_service: Optional[SearchService] = None
_service_lock = threading.Lock()
JOB_ID = "content_search_reindex"


def index_path() -> Path:
    import database  # the index lives next to the app's main database
    return Path(database.DB_PATH).parent / "content_index.db"


def service() -> SearchService:
    global _service
    with _service_lock:
        if _service is None or _service.store.path != index_path():
            _service = SearchService(index_path())
        return _service


def startup() -> None:
    """Called from the app's lifespan: schedule re-indexing (only runs once the user enabled search)."""
    try:
        import scheduler
        if _close_thread not in work.thread_ending:
            work.thread_ending.append(_close_thread)
        s = service().settings()
        if s["schedule_hours"]:
            scheduler.add_interval_job(lambda: service().scheduled_run(), hours=s["schedule_hours"], job_id=JOB_ID)
    except Exception:
        log.exception("could not schedule search re-indexing")


def _close_thread() -> None:
    """The index keeps one connection per thread: close the one of a thread that ends."""
    if _service is not None:
        _service.store.close()


def shutdown() -> None:
    if _service is not None:
        _service.cancel()
        _service.wait(5)


def fast_explorer_search(root_path: str, query: str, limit: int) -> Optional[list[str]]:
    """Used by /explorer/search; None means 'walk the disk instead'."""
    try:
        return fast_name_search(service(), root_path, query, limit)
    except Exception:
        return None


# ---------------------------------------------------------------------------

class FoldersRequest(BaseModel):
    folders: Optional[list[str]] = None     # replace the list
    add: list[str] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)


class SettingsRequest(BaseModel):
    max_file_mb: Optional[int] = None
    ocr_enabled: Optional[bool] = None
    semantic_enabled: Optional[bool] = None
    schedule_hours: Optional[int] = None
    pause_on_battery_saver: Optional[bool] = None
    excluded: Optional[list[str]] = None


class QueryRequest(BaseModel):
    query: str = Field(..., max_length=500)
    ignore: list[str] = Field(default_factory=list)   # chip keys the user removed
    limit: int = Field(30, ge=1, le=200)
    mode: str = Field("hybrid", pattern="^(hybrid|words|meaning)$")
    collection: Optional[str] = Field(None, max_length=60)   # restrict to one Smart Collection


class StartRequest(BaseModel):
    full: bool = False


@router.get("/folders")
def get_folders():
    s = service().settings()
    return {"folders": s["folders"], "excluded": s["excluded"]}


@router.post("/folders")
@work.reads()
def post_folders(req: FoldersRequest):
    svc = service()
    current = svc.settings()["folders"]
    folders = list(req.folders) if req.folders is not None else list(current)
    folders += [f for f in req.add if f not in folders]
    folders = [f for f in folders if f not in set(req.remove)]
    result = svc.set_folders(folders)
    if req.exclude:
        result["excluded"] = svc.exclude(req.exclude)
    else:
        result["excluded"] = svc.settings()["excluded"]
    return result


@router.get("/settings")
def get_settings():
    svc = service()
    return {**svc.settings(), "fts5": fts5_available(), "meaning": emb_mod.embedder_status(),
            "index_path": str(svc.store.path)}


@router.post("/settings")
@work.reads()
def post_settings(req: SettingsRequest):
    changes = req.model_dump(exclude_none=True)
    svc = service()
    if "excluded" in changes:
        svc.update_settings({"excluded": []})
        svc.exclude(changes.pop("excluded"))
    out = svc.update_settings(changes)
    if "schedule_hours" in changes:
        startup()
    return out


@router.post("/index/start")
@work.reads()
def index_start(req: Optional[StartRequest] = None):
    return service().start(full=bool(req and req.full))


@router.post("/index/pause")
@work.reads()
def index_pause():
    service().pause("paused by you")
    return service().status()


@router.post("/index/resume")
@work.reads()
def index_resume():
    service().resume()
    return service().status()


@router.post("/index/cancel")
@work.reads()
def index_cancel():
    service().cancel()
    return {"cancelled": True}


@router.get("/index/status")
def index_status():
    return service().status()


@router.delete("/index")
def index_delete():
    service().wipe()
    return {"deleted": True}


@router.post("/query")
@work.reads("Searching inside files")
def query(req: QueryRequest):
    if req.collection and not colls.known(req.collection):
        raise HTTPException(400, "Unknown collection")
    if not req.query.strip() and not req.collection:
        raise HTTPException(400, "Type something to search for")
    return run_query(service(), req.query, req.ignore, req.limit, None, req.mode, req.collection)


@router.get("/sources")
def get_sources(limit: int = 5000):
    """Files in the searched folders grouped by where they were downloaded from (Windows only)."""
    store = service().store
    rows = store.conn.execute("SELECT path, name, size, mtime FROM files ORDER BY mtime DESC LIMIT ?",
                              (max(1, min(limit, 20000)),)).fetchall()
    files = [dict(r) for r in rows]
    result = provenance.group_by_source(files)
    result["supported"] = provenance.os.name == "nt"
    return result


@router.get("/collections")
def get_collections():
    """Smart Collections with how many files are in each, plus counts of sensitive kinds."""
    store = service().store
    counts = store.collection_counts()
    out = [{**c, "count": counts.get(c["name"], 0)} for c in colls.collection_info()]
    sens = store.sensitive_counts()
    return {"collections": out,
            "sensitive": [{"kind": k, "label": colls.SENSITIVE_LABELS[k], "count": n}
                          for k, n in sens.items() if k in colls.SENSITIVE_LABELS],
            "indexed_files": store.stats()["files"]}
