"""
WindowsStorageSense — Python FastAPI backend.

Exposes a local HTTP API on port 8765.
All communication with the Electron frontend goes through this API.

Run:  uvicorn main:app --host 127.0.0.1 --port 8765
"""

import argparse
import json
import logging
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional, Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from database import init_db, get_connection, set_setting
from scanner import (
    list_drives,
    start_scan,
    stop_scan,
    get_scan_status,
    get_top_files,
    get_category_summary,
    get_latest_session_id,
    mark_interrupted_sessions,
)
from duplicate_finder import (
    delete_duplicates,
    get_duplicate_groups,
    run_duplicate_scan,
    scan_status as duplicate_scan_status,
)
from stale_files import get_stale_files
from junk_cleaner import scan_junk, delete_junk_categories
from startup_manager import list_startup_items, toggle_startup_item
from game_library import detect_all_games, get_games_from_db, get_total_game_size
from drive_optimizer import get_drive_optimization
from download_manager import list_downloads, organize_downloads, delete_stale_downloads
from scheduler import start_scheduler, stop_scheduler, register_windows_task
from safety import LIBRARY_FOLDERS, user_home
from trash import trash_paths
import file_explorer as fe
import explorer_ops
from explorer_api import router as explorer_router
import media_organizer as mo
import quick_transfer as qt
import smart_optimizer as so
import deep_analyzer as da
import internet_transfer as it_
import system_monitor as sm
import report_exporter as re_
from auth import TOKEN_HEADER, TokenAuthMiddleware, token_ok
from viewer_api import router as viewer_router
from archive_api import router as archive_router
import content_search.api as content_search
from home_api import router as home_router
from organiser.api import mark_interrupted_runs, repair_interrupted_runs, router as organiser_router
from papers_backup import router as backup_router
import unfinished
import work

APP_VERSION = "3.1.0"
logger = logging.getLogger("storageSense")

# ---------------------------------------------------------------------------
# Local API authentication: see auth.py
# ---------------------------------------------------------------------------

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
ALLOWED_ORIGINS = [
    "app://viewer",            # packaged Electron UI
    "file://",                 # packaged Electron app (file:// pages)
    "null",                    # some Chromium versions send this for file://
    "http://localhost:3000",   # Vite dev server
    "http://127.0.0.1:3000",
]


def _token_ok(request: Request) -> bool:
    return token_ok(request.headers)


# ---------------------------------------------------------------------------
# Simple in-memory response cache
# ---------------------------------------------------------------------------

class _Cache:
    """Lightweight TTL cache for expensive read-only endpoints.

    ``generation`` goes up on every invalidation, so a background refresh that
    started before a clean-up can tell that its result is already out of date."""

    def __init__(self):
        self._store: dict[str, tuple[float, object]] = {}
        self.generation = 0

    def get(self, key: str, ttl: float) -> Optional[Any]:
        entry = self._store.get(key)
        if entry and (time.monotonic() - entry[0]) < ttl:
            return entry[1]
        return None

    def peek(self, key: str) -> Optional[tuple[float, Any]]:
        """(age in seconds, value) whatever the age, or None."""
        entry = self._store.get(key)
        return (time.monotonic() - entry[0], entry[1]) if entry else None

    def set(self, key: str, value: Any, generation: Optional[int] = None) -> bool:
        if generation is not None and generation != self.generation:
            return False
        self._store[key] = (time.monotonic(), value)
        return True

    def invalidate(self, key: str) -> None:
        self.generation += 1
        self._store.pop(key, None)

    def invalidate_all(self) -> None:
        self.generation += 1
        self._store.clear()


_cache = _Cache()


# ---------------------------------------------------------------------------
# App lifecycle
# ---------------------------------------------------------------------------

def _recover_interrupted_moves() -> None:
    """After a crash, power cut or forced quit: repair the journals of
    Organise runs and Files copies/moves, and remove half-written copies.
    What was cut off is read now, before anything new can start. Looking at the
    files themselves has its own threads: the drive may be the one that got stuck."""
    unfinished.recover()
    try:
        runs = mark_interrupted_runs()
        copies = explorer_ops.left_journals()
    except Exception:
        logger.exception("could not read what was interrupted")
        return

    def check(what: str, repair, left) -> None:
        try:
            repair(left)
        except Exception:
            logger.exception("could not check %s", what)
    for what, repair, left in (("interrupted organise runs", repair_interrupted_runs, runs),
                               ("interrupted copies", explorer_ops.recover_transfers, copies)):
        if left:
            threading.Thread(target=check, args=(what, repair, left), name="recover", daemon=True).start()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    mark_interrupted_sessions()
    _recover_interrupted_moves()
    start_scheduler()
    content_search.startup()
    yield
    content_search.shutdown()
    stop_scheduler()


app = FastAPI(
    title="Adukku API",
    version=APP_VERSION,
    lifespan=lifespan,
    # This local-only app does not export traces, metrics or logs.
    telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


# Added last = outermost: host check first, then CORS (which answers
# preflights), then the token / signed-URL check.
app.add_middleware(TokenAuthMiddleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Range", TOKEN_HEADER, work.PATIENT_HEADER],
    # pdf.js and media elements need these to use byte-range requests.
    expose_headers=["Accept-Ranges", "Content-Range", "Content-Length"],
)
app.router.route_class = work.WorkRoute     # one stuck request never holds up another: see work.py
app.include_router(work.router)
app.include_router(viewer_router)
app.include_router(archive_router)
app.include_router(content_search.router)
app.include_router(home_router)
app.include_router(organiser_router)
app.include_router(backup_router)
app.include_router(explorer_router)


# What a person can rely on when work that changes files was cut off half-way
# (shown by unfinished.py the next time Adukku starts).
BIN = "Anything already removed is in the Recycle Bin; the rest is where it was."
MOVES = ("Adukku removes an original only after its copy is complete, so files that were not "
         "finished are still in their old place.")


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class ScanRequest(BaseModel):
    drive_paths: list[str]


class DeleteJunkRequest(BaseModel):
    category_ids: list[str]
    session_id: Optional[int] = None
    dry_run: bool = False


class UninstallRequest(BaseModel):
    app_name: str
    # Ignored: the command is always read from the registry by the backend.
    uninstall_cmd: Optional[str] = None


class DeleteLeftoversRequest(BaseModel):
    app_name: str
    paths: list[str]
    install_location: str = ""
    publisher: str = ""
    dry_run: bool = False


class ToggleStartupRequest(BaseModel):
    name: str
    enabled: bool
    location: Optional[str] = None
    source_path: str = ""


class SettingRequest(BaseModel):
    key: str
    value: str


class DeleteFilesRequest(BaseModel):
    paths: list[str]
    dry_run: bool = False


class DeleteDuplicatesRequest(BaseModel):
    group_id: int
    paths: list[str]
    dry_run: bool = False


# --- File Explorer ---

class CreateFolderRequest(BaseModel):
    parent_path: str
    name: str


class RenameRequest(BaseModel):
    path: str
    new_name: str


class MoveRequest(BaseModel):
    paths: list[str]
    destination: str


class CopyRequest(BaseModel):
    paths: list[str]
    destination: str


class DeleteItemsRequest(BaseModel):
    paths: list[str]
    dry_run: bool = False


class OpenFileRequest(BaseModel):
    path: str


class SearchRequest(BaseModel):
    root_path: str
    query: str
    limit: int = 200


# --- Media Organizer ---

class MediaPreviewRequest(BaseModel):
    scan_paths: list[str]
    categories: list[str] | None = None


class MediaOrganizeRequest(BaseModel):
    scan_paths: list[str]
    categories: list[str] | None = None
    dry_run: bool = False


# --- Quick Transfer ---

class ShareStartRequest(BaseModel):
    file_paths: list[str]
    port: int = 0


# --- Smart Optimizer ---

class DeleteEmptyFoldersRequest(BaseModel):
    paths: list[str]
    dry_run: bool = False


class ScanPathsRequest(BaseModel):
    root_paths: list[str]


class MergeFoldersRequest(BaseModel):
    source: str
    destination: str
    dry_run: bool = True


class MoveFilesRequest(BaseModel):
    paths: list[str]
    destination: str


# --- Internet Transfer ---

class InternetUploadRequest(BaseModel):
    file_path: str
    expires: str = "14d"


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/health")
async def health(request: Request):
    # "async", so it only needs the server's own loop: it still answers when every
    # drive is stuck, and the shell can trust silence to mean the process hangs.
    # Unauthenticated so the shell can poll it during startup. "authenticated"
    # tells the shell whether the process on this port is the one it launched.
    return {"status": "ok", "version": APP_VERSION, "authenticated": _token_ok(request)}


# ---------------------------------------------------------------------------
# Drives
# ---------------------------------------------------------------------------

@app.get("/drives")
def get_drives():
    return {"drives": list_drives()}


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------

@app.post("/scan/start")
@work.reads("Starting the scan")
def api_start_scan(req: ScanRequest):
    session_id = start_scan(req.drive_paths)
    _cache.invalidate_all()
    return {"session_id": session_id, "status": "started"}


@app.post("/scan/{session_id}/stop")
@work.reads()
def api_stop_scan(session_id: int):
    return {"stopping": stop_scan(session_id)}


@app.get("/scan/{session_id}/status")
def api_scan_status(session_id: int):
    return get_scan_status(session_id)


@app.get("/scan/latest")
def api_latest_session():
    sid = get_latest_session_id()
    if sid is None:
        return {"session_id": None}
    return get_scan_status(sid)


def _session_or_latest(session_id: Optional[int]) -> Optional[int]:
    return session_id if session_id is not None else get_latest_session_id()


# ---------------------------------------------------------------------------
# Dashboard / Overview
# ---------------------------------------------------------------------------

DASHBOARD_TTL = 30          # seconds before the dashboard is refreshed
_dashboard_refreshing = threading.Lock()


def _refresh_dashboard_in_background() -> None:
    """Rebuild the dashboard on a background thread, one refresh at a time."""
    if not _dashboard_refreshing.acquire(blocking=False):
        return                  # a refresh is already running

    def run():
        try:
            gen = _cache.generation
            result = _build_dashboard()
            if result.get("has_data"):
                _cache.set("dashboard", result, generation=gen)
        except Exception:
            logger.exception("dashboard refresh failed")
        finally:
            _dashboard_refreshing.release()

    threading.Thread(target=run, name="dashboard-refresh", daemon=True).start()


@app.get("/dashboard")
@work.reads("Checking your PC")
def api_dashboard():
    """Aggregated dashboard data loaded from cached SQLite results.

    Stale-while-revalidate: once the cached copy is older than DASHBOARD_TTL it
    is still returned at once, and a fresh one is built in the background
    (scan_junk walks the junk folders, which can take seconds). Only the first
    load, or the first after a clean-up invalidated the cache, waits."""
    entry = _cache.peek("dashboard")
    if entry is not None:
        age, value = entry
        if age >= DASHBOARD_TTL:
            _refresh_dashboard_in_background()
        return value
    gen = _cache.generation
    result = _build_dashboard()
    if result.get("has_data"):          # "no scan yet" is checked again every time
        _cache.set("dashboard", result, generation=gen)
    return result


def _build_dashboard() -> dict:
    sid = get_latest_session_id()
    if sid is None:
        return {"has_data": False}

    drives = list_drives()
    top_files = get_top_files(sid, limit=5)
    categories = get_category_summary(sid)

    # System health score (0-100)
    junk_info = scan_junk(sid)
    total_junk = sum(c.get("size_bytes", 0) for c in junk_info if c.get("can_clean"))
    total_drive_space = sum(d.get("total_bytes", 0) for d in drives)
    junk_pct = (total_junk / total_drive_space * 100) if total_drive_space else 0
    health_score = max(0, min(100, int(100 - junk_pct * 2)))

    quick_wins = []
    downloads_info = list_downloads()
    if downloads_info["total_bytes"] > 1_073_741_824:
        gb = downloads_info["total_bytes"] / 1_073_741_824
        quick_wins.append({
            "title": "Downloads Folder",
            "description": f"Your Downloads folder has {gb:.1f} GB — review it",
            "action": "downloads",
            "bytes": downloads_info["total_bytes"],
        })
    if total_junk > 536_870_912:
        gb = total_junk / 1_073_741_824
        quick_wins.append({
            "title": "Junk Files",
            "description": f"{gb:.1f} GB of junk files detected — clean now",
            "action": "junk",
            "bytes": total_junk,
        })

    result = {
        "has_data": True,
        "session_id": sid,
        "drives": drives,
        "top_files": top_files,
        "categories": categories,
        "health_score": health_score,
        "junk_bytes": total_junk,
        "quick_wins": quick_wins,
        "system": sm.get_full_snapshot(),
    }
    return result


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

@app.get("/files/top")
def api_top_files(session_id: Optional[int] = None, limit: int = 50):
    session_id = _session_or_latest(session_id)
    if session_id is None:
        return {"files": []}
    return {"files": get_top_files(session_id, limit=limit)}


@app.get("/files/categories")
def api_categories(session_id: Optional[int] = None):
    session_id = _session_or_latest(session_id)
    if session_id is None:
        return {"categories": []}
    return {"categories": get_category_summary(session_id)}


@app.get("/files/by-category/{category}")
def api_files_by_category(category: str, session_id: Optional[int] = None, limit: int = 200):
    session_id = _session_or_latest(session_id)
    if session_id is None:
        return {"files": []}
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT path, name, extension, size_bytes, category, last_accessed, last_modified, drive_path
            FROM files
            WHERE session_id=? AND category=? AND is_symlink=0
            ORDER BY size_bytes DESC
            LIMIT ?
            """,
            (session_id, category, limit),
        ).fetchall()
        return {"category": category, "files": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/files/delete")
@work.changes("Moving files to the Recycle Bin", can_stop=True, safe=BIN)
def api_delete_files(req: DeleteFilesRequest):
    """Send files to the Recycle Bin. Never a permanent delete."""
    result = trash_paths(req.paths, dry_run=req.dry_run)
    _cache.invalidate("dashboard")
    return {
        "dry_run": req.dry_run,
        "deleted": result["count"],
        "paths": result["paths"],
        "bytes": result["bytes"],
        "skipped": result["skipped"],
        "errors": result["skipped"] + result["errors"],
    }


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------

@app.post("/duplicates/scan")
@work.reads()
def api_find_duplicates(session_id: Optional[int] = None):
    session_id = _session_or_latest(session_id)
    if session_id is None:
        raise HTTPException(404, "No scan session found. Run a disk scan first.")
    # Its own thread: comparing files can take an hour, or for ever on a dead drive.
    threading.Thread(target=run_duplicate_scan, args=(session_id,), name="duplicate-scan", daemon=True).start()
    return {"status": "started", "session_id": session_id}


@app.get("/duplicates")
def api_get_duplicates(session_id: Optional[int] = None):
    session_id = _session_or_latest(session_id)
    if session_id is None:
        return {"groups": [], "scan_status": "idle", "scanning": False}
    status = duplicate_scan_status(session_id)
    return {
        "groups": get_duplicate_groups(session_id),
        "scan_status": status,
        "scanning": status == "running",
    }


@app.post("/duplicates/delete")
@work.changes("Moving copies to the Recycle Bin", can_stop=True, safe=BIN)
def api_delete_duplicates(req: DeleteDuplicatesRequest):
    """Recycle chosen copies; always keeps at least one verified copy."""
    result = delete_duplicates(req.group_id, req.paths, dry_run=req.dry_run)
    if "error" in result:
        raise HTTPException(404, result["error"])
    _cache.invalidate("dashboard")
    return result


# ---------------------------------------------------------------------------
# Stale Files
# ---------------------------------------------------------------------------

@app.get("/stale")
def api_stale_files(session_id: Optional[int] = None, threshold_days: int = 365):
    session_id = _session_or_latest(session_id)
    if session_id is None:
        return {"files": [], "total_bytes": 0}
    return get_stale_files(session_id, threshold_days=threshold_days)


# ---------------------------------------------------------------------------
# Junk Cleaner
# ---------------------------------------------------------------------------

@app.get("/junk/scan")
@work.reads("Looking for junk")
def api_junk_scan(session_id: Optional[int] = None):
    return {"categories": scan_junk(_session_or_latest(session_id))}


@app.post("/junk/delete")
@work.changes("Cleaning up junk", can_stop=True, safe=BIN)
def api_junk_delete(req: DeleteJunkRequest):
    result = delete_junk_categories(req.category_ids, dry_run=req.dry_run)
    _cache.invalidate("dashboard")
    return result


# ---------------------------------------------------------------------------
# Uninstaller
# ---------------------------------------------------------------------------

@app.get("/apps")
@work.reads("Listing your apps")
def api_list_apps():
    try:
        from uninstaller import list_installed_apps
        return {"apps": list_installed_apps()}
    except Exception as e:
        return {"apps": [], "error": str(e)}


@app.post("/apps/uninstall")
@work.reads("Starting the uninstaller")
def api_uninstall(req: UninstallRequest):
    """Starts the app's own uninstaller in the background; follow it with
    GET /apps/uninstall/{job_id}."""
    from uninstaller import uninstall_app
    return uninstall_app(req.app_name)


@app.get("/apps/uninstall/{job_id}")
def api_uninstall_status(job_id: str):
    from uninstaller import uninstall_status
    status = uninstall_status(job_id)
    if status is None:
        raise HTTPException(404, "Unknown uninstall job")
    return status


@app.post("/apps/uninstall/{job_id}/cancel")
@work.reads("Stopping")
def api_uninstall_cancel(job_id: str):
    from uninstaller import cancel_uninstall
    status = cancel_uninstall(job_id)
    if status is None:
        raise HTTPException(404, "Unknown uninstall job")
    return status


@app.get("/apps/leftovers")
@work.reads("Looking for leftovers")
def api_leftovers(app_name: str, install_location: str = "", publisher: str = ""):
    from uninstaller import find_leftovers
    return find_leftovers(app_name, install_location, publisher)


@app.post("/apps/leftovers/delete")
@work.changes("Removing leftovers", can_stop=True, safe=BIN)
def api_delete_leftovers(req: DeleteLeftoversRequest):
    from uninstaller import delete_leftovers
    return delete_leftovers(req.app_name, req.paths, req.install_location,
                            publisher=req.publisher, dry_run=req.dry_run)


# ---------------------------------------------------------------------------
# Startup Manager
# ---------------------------------------------------------------------------

@app.get("/startup")
@work.reads("Listing startup apps")
def api_startup_items():
    try:
        return {"items": list_startup_items()}
    except Exception as e:
        return {"items": [], "error": str(e)}


@app.post("/startup/toggle")
@work.reads("Changing a startup app")
def api_toggle_startup(req: ToggleStartupRequest):
    return toggle_startup_item(req.name, req.location, req.enabled, source_path=req.source_path)


# ---------------------------------------------------------------------------
# Game Library
# ---------------------------------------------------------------------------

@app.get("/games")
@work.reads("Looking for games")
def api_games(rescan: bool = False):
    games = detect_all_games() if rescan else get_games_from_db()
    return {"games": games, "total_bytes": get_total_game_size()}


# ---------------------------------------------------------------------------
# Drive Optimizer
# ---------------------------------------------------------------------------

@app.get("/drives/optimize")
def api_drive_optimize(session_id: Optional[int] = None):
    session_id = _session_or_latest(session_id)
    if session_id is None:
        return {"recommendations": {"applicable": False}}
    return get_drive_optimization(session_id)


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------

@app.get("/downloads")
@work.reads("Opening Downloads")
def api_downloads(stale_days: int = 90):
    return list_downloads(stale_days=stale_days)


@app.post("/downloads/organize")
@work.reads("Looking through your Downloads folder")
def api_organize_downloads(dry_run: bool = True):
    # Preview by default; the real run goes through Organise my PC's engine
    # (journal, progress at /organiser/status, Undo at /organiser/runs/{id}/undo).
    try:
        return organize_downloads(dry_run=dry_run)
    except RuntimeError as exc:          # another organise run is going
        raise HTTPException(409, str(exc))


@app.post("/downloads/delete-stale")
@work.changes("Moving old downloads to the Recycle Bin", can_stop=True, safe=BIN)
def api_delete_stale_downloads(stale_days: int = 90, dry_run: bool = False):
    result = delete_stale_downloads(stale_days=stale_days, dry_run=dry_run)
    if "error" in result:
        raise HTTPException(400, result["error"])
    _cache.invalidate("dashboard")
    return result


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@app.get("/settings")
def api_get_settings():
    conn = get_connection()
    try:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


@app.post("/settings")
@work.reads("Saving")
def api_set_setting(req: SettingRequest):
    set_setting(req.key, req.value)
    return {"success": True}


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

@app.post("/scheduler/register-task")
@work.reads("Asking Windows")
def api_register_task(interval_days: int = 7):
    return register_windows_task(interval_days=interval_days)


# ---------------------------------------------------------------------------
# File Explorer
# ---------------------------------------------------------------------------

@app.get("/explorer/list")
@work.reads("Opening {path}")
def api_explorer_list(path: str, show_hidden: bool = False):
    try:
        listing = fe.list_directory(path, show_hidden=show_hidden)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except NotADirectoryError as e:
        raise HTTPException(400, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    # Everything in a listing is already plain text, numbers and booleans. If it
    # were returned as a dict, FastAPI would check and copy each value first,
    # which took most of the time on a folder of 100,000 files.
    return Response(json.dumps(listing, separators=(",", ":")), media_type="application/json")


@app.get("/explorer/quick-access")
def api_quick_access():
    return {"locations": fe.get_quick_access()}


@app.post("/explorer/folder")
def api_create_folder(req: CreateFolderRequest):
    try:
        made = fe.create_folder(req.parent_path, req.name)
        explorer_ops.record_undo("new_folder", f"New folder {req.name}", path=made["path"])
        return made
    except (PermissionError, FileExistsError) as e:
        raise HTTPException(403, str(e))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))


@app.post("/explorer/rename")
def api_rename(req: RenameRequest):
    try:
        return fe._format_entry(Path(explorer_ops.rename_with_undo(req.path, req.new_name)))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))


@app.post("/explorer/move")
@work.changes("Moving files to {destination}", can_stop=True, safe=MOVES)
def api_move(req: MoveRequest):
    return fe.move_items(req.paths, req.destination)


@app.post("/explorer/copy")
@work.changes("Copying files to {destination}", can_stop=True, safe=MOVES)
def api_copy(req: CopyRequest):
    return fe.copy_items(req.paths, req.destination)


@app.post("/explorer/delete")
@work.changes("Moving files to the Recycle Bin", can_stop=True, safe=BIN)
def api_explorer_delete(req: DeleteItemsRequest):
    result = fe.delete_items(req.paths, dry_run=req.dry_run)
    if not req.dry_run and result["deleted"]:
        n = len(result["deleted"])
        explorer_ops.record_undo("delete", f"Delete of {n} item{'s' if n != 1 else ''}",
                                 paths=list(result["deleted"]))
    return result


@app.post("/explorer/open")
@work.reads("Opening {path}")
def api_open_file(req: OpenFileRequest):
    return fe.open_file(req.path)


@app.post("/explorer/open-in-explorer")
@work.reads("Opening File Explorer")
def api_open_in_explorer(req: OpenFileRequest):
    return fe.open_in_explorer(req.path)


@app.get("/explorer/search")
@work.reads("Searching {root_path}")
def api_explorer_search(root_path: str, query: str, limit: int = 200):
    # Fast path: answer from the search index when it covers this folder.
    hits = content_search.fast_explorer_search(root_path, query, limit)
    if hits is not None:
        return {"results": [fe._format_entry(Path(p)) for p in hits], "source": "index"}
    return {"results": fe.search_files(root_path, query, limit), "source": "disk"}


# ---------------------------------------------------------------------------
# Media Organizer
# ---------------------------------------------------------------------------

@app.post("/media/preview")
@work.reads("Looking for photos, music and videos")
def api_media_preview(req: MediaPreviewRequest):
    return mo.preview_organization(req.scan_paths, req.categories)


@app.post("/media/organize")
@work.changes("Moving photos, music and videos to their folders", can_stop=True, safe=MOVES)
def api_media_organize(req: MediaOrganizeRequest):
    return mo.organize_media(req.scan_paths, req.categories, dry_run=req.dry_run)


@app.get("/media/library-stats")
@work.reads("Measuring your libraries")
def api_library_stats():
    return mo.get_library_stats()


# ---------------------------------------------------------------------------
# Quick Transfer
# ---------------------------------------------------------------------------

@app.post("/transfer/start")
@work.reads("Starting")
def api_transfer_start(req: ShareStartRequest):
    result = qt.start_share(req.file_paths, port=req.port)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return result


@app.post("/transfer/stop")
@work.reads("Stopping")
def api_transfer_stop():
    return qt.stop_share()


@app.get("/transfer/status")
def api_transfer_status():
    return qt.get_share_status()


# ---------------------------------------------------------------------------
# Smart Optimizer
# ---------------------------------------------------------------------------

@app.post("/optimizer/empty-folders/scan")
@work.reads("Looking for empty folders")
def api_scan_empty(req: ScanPathsRequest):
    return {"folders": so.scan_empty_folders(req.root_paths)}


@app.post("/optimizer/empty-folders/delete")
@work.changes("Moving empty folders to the Recycle Bin", can_stop=True, safe=BIN)
def api_delete_empty(req: DeleteEmptyFoldersRequest):
    return so.delete_empty_folders(req.paths, dry_run=req.dry_run)


@app.post("/optimizer/similar-folders/scan")
@work.reads("Looking for similar folders")
def api_similar_folders(req: ScanPathsRequest):
    return {"groups": so.find_similar_folders(req.root_paths)}


@app.post("/optimizer/merge-folders")
@work.changes("Merging {source} into {destination}", can_stop=True, safe=MOVES)
def api_merge_folders(req: MergeFoldersRequest):
    return so.merge_folders(req.source, req.destination, dry_run=req.dry_run)


@app.get("/optimizer/c-drive-hogs")
@work.reads("Measuring the biggest folders")
def api_c_drive_hogs(min_size_mb: int = 100, top_n: int = 25):
    return {"hogs": so.get_c_drive_hogs(min_size_mb=min_size_mb, top_n=top_n)}


@app.get("/optimizer/drive-placement")
@work.reads("Looking at your drives")
def api_drive_placement():
    return so.get_drive_placement_advice()


@app.post("/optimizer/scattered-files/scan")
@work.reads("Looking for scattered files")
def api_scattered_files(req: ScanPathsRequest):
    return {"files": so.find_scattered_files(req.root_paths)}


@app.post("/optimizer/scattered-files/consolidate")
@work.changes("Moving files to {destination}", can_stop=True, safe=MOVES)
def api_consolidate_scattered(req: MoveFilesRequest):
    return fe.move_items(req.paths, req.destination)


# ---------------------------------------------------------------------------
# Deep Analyzer
# ---------------------------------------------------------------------------

@app.post("/analyzer/run")
@work.reads("Taking a deep look")
def api_analyzer_run(req: ScanPathsRequest, top_files: int = 50):
    return da.analyze(req.root_paths, top_files=top_files)


@app.post("/analyzer/largest-files")
@work.reads("Looking for the biggest files")
def api_largest_files(req: ScanPathsRequest, limit: int = 100):
    return {"files": da.get_largest_files(req.root_paths, limit=limit)}


@app.post("/analyzer/extension-stats")
@work.reads("Counting file types")
def api_extension_stats(req: ScanPathsRequest):
    return {"stats": da.get_extension_stats(req.root_paths)}


@app.post("/analyzer/age-distribution")
@work.reads("Looking at how old files are")
def api_age_distribution(req: ScanPathsRequest):
    return {"buckets": da.get_age_distribution(req.root_paths)}


@app.post("/analyzer/orphaned-files")
@work.reads("Looking for leftovers")
def api_orphaned_files(req: ScanPathsRequest, limit: int = 200):
    return {"files": da.find_orphaned_files(req.root_paths, limit=limit)}


@app.get("/analyzer/folder-tree")
@work.reads("Measuring {root_path}")
def api_folder_tree(root_path: str, depth: int = 3):
    return da.get_folder_tree(root_path, depth=depth)


# ---------------------------------------------------------------------------
# Internet & Bluetooth Transfer
# ---------------------------------------------------------------------------

@app.post("/transfer/internet-upload")
@work.reads("Uploading {file_path}")
def api_internet_upload(req: InternetUploadRequest):
    """Upload one file the user picked to file.io (the app's only outbound call)."""
    result = it_.upload_file(req.file_path, expires=req.expires)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return result


@app.post("/transfer/bluetooth")
@work.reads("Asking Windows")
def api_bluetooth_send():
    return it_.launch_bluetooth_send()


# ---------------------------------------------------------------------------
# System Monitor
# ---------------------------------------------------------------------------

@app.get("/system/stats")
def api_system_stats():
    """Real-time CPU, RAM, disk I/O, and network snapshot."""
    return sm.get_full_snapshot()


@app.get("/system/processes")
def api_system_processes(limit: int = 15):
    """Top processes by CPU usage."""
    return {"processes": sm.get_top_processes(limit=limit)}


# ---------------------------------------------------------------------------
# One-click cleanup
# ---------------------------------------------------------------------------

ONE_CLICK_FOLDERS = ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos")


class OneClickCleanupRequest(BaseModel):
    junk_session_id: Optional[int] = None
    delete_empty_folders: bool = True
    # Ignored: empty-folder cleanup is limited to the user's library folders.
    root_paths: list[str] = []
    dry_run: bool = False


def one_click_folders() -> list[str]:
    home = user_home()
    return [os.path.join(home, name) for name in ONE_CLICK_FOLDERS
            if name in LIBRARY_FOLDERS and os.path.isdir(os.path.join(home, name))]


@app.post("/cleanup/one-click")
@work.changes("Cleaning up", can_stop=True, safe=BIN)
def api_one_click_cleanup(req: OneClickCleanupRequest):
    """Safe automatic cleanup: cleanable junk plus empty folders in the user's
    library folders. Everything goes to the Recycle Bin; the Recycle Bin
    itself is never emptied here. Use dry_run to preview."""
    report: dict = {"dry_run": req.dry_run, "steps": [], "errors": [], "bytes": 0}

    try:
        junk_cats = scan_junk(_session_or_latest(req.junk_session_id))
        ids = [c["id"] for c in junk_cats if c.get("can_clean") and not c.get("permanent")]
        result = delete_junk_categories(ids, dry_run=req.dry_run) if ids else {
            "deleted_bytes": 0, "categories": [], "errors": []}
        report["steps"].append({
            "step": "Junk Cleaner",
            "deleted": sum(c.get("count", 0) for c in result.get("categories", [])),
            "bytes": result.get("deleted_bytes", 0),
            "errors": result.get("errors", []),
        })
        report["bytes"] += result.get("deleted_bytes", 0)
    except Exception as exc:
        report["errors"].append(f"Junk clean failed: {exc}")

    if req.delete_empty_folders:
        try:
            empty = so.scan_empty_folders(one_click_folders())
            result = so.delete_empty_folders([f["path"] for f in empty], dry_run=req.dry_run)
            report["steps"].append({
                "step": "Empty Folders",
                "deleted": result.get("deleted", 0),
                "bytes": 0,
                "errors": result.get("errors", []),
            })
        except Exception as exc:
            report["errors"].append(f"Empty folder clean failed: {exc}")

    _cache.invalidate("dashboard")
    return report


# ---------------------------------------------------------------------------
# Report export
# ---------------------------------------------------------------------------

@app.get("/report/export")
def api_export_report(session_id: Optional[int] = None):
    """Generate and return a self-contained HTML storage report."""
    html = re_.generate_html_report(session_id=session_id)
    return Response(
        content=html,
        media_type="text/html",
        headers={"Content-Disposition": "attachment; filename=storage-sense-report.html"},
    )


# ---------------------------------------------------------------------------
# Cache control
# ---------------------------------------------------------------------------

@app.post("/cache/invalidate")
@work.reads("Working")
def api_invalidate_cache():
    """Manually invalidate all cached responses (called after scan completes)."""
    _cache.invalidate_all()
    return {"cleared": True}


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--background-scan", action="store_true")
    parser.add_argument("--self-check", metavar="OUT_JSON",
                        help="check the bundled search components, write JSON, exit")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    # ── File-based logging for packaged (PyInstaller) builds ─────────────────
    # When PyInstaller compiles with console=False, stdout/stderr are suppressed.
    # We redirect all logging to a file so startup errors can be diagnosed.
    log_dir = Path(
        os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    ) / "WindowsStorageSense"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "backend.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            # Only add StreamHandler if stdout is actually available
            *([] if getattr(sys, "frozen", False) else [logging.StreamHandler(sys.stdout)]),
        ],
    )
    logger.info("Backend %s starting — log: %s", APP_VERSION, log_file)

    if args.self_check:
        from content_search.selfcheck import run_self_check
        results = run_self_check(args.self_check)
        sys.exit(0 if all(r["ok"] for r in results.values()) else 1)
    elif args.background_scan:
        # Called by Task Scheduler
        init_db()
        from scheduler import _run_background_scan
        _run_background_scan()
    else:
        import uvicorn
        # Pass the app object: a "main:app" string would import this file a
        # second time under a different module name.
        uvicorn.run(app, host=args.host, port=args.port, reload=False)
