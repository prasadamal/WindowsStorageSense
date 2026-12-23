"""Routes for "Organise my PC" under /organiser/*. All behind the API token."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import database
import safety
import work
from scanner import list_drives

from . import executor, known_folders, planner, settings as cfg, walk

router = APIRouter(prefix="/organiser", route_class=work.WorkRoute)
SETTINGS_KEY = "organiser_settings"
PLAN_TTL = 3600

_plans: dict[str, dict] = {}
_plans_lock = threading.Lock()
_runner: Optional[executor.Runner] = None


def runner() -> executor.Runner:
    global _runner
    if _runner is None:
        _runner = executor.Runner(database.get_connection)
    return _runner


def busy() -> list[str]:
    return ["Organising your files"] if _runner is not None and _runner.running else []


work.background_jobs.append(busy)
work.background_stops.append(lambda: _runner.cancel() if _runner is not None else None)


def _games() -> list[dict]:
    try:
        from game_library import get_games_from_db
        return get_games_from_db()
    except Exception:
        return []


def _answering_drives() -> list[dict]:
    """Nothing is planned for a drive that is not answering."""
    return [d for d in list_drives() if not d.get("not_answering")]


def mark_interrupted_runs() -> list[int]:
    conn = database.get_connection()
    try:
        return executor.mark_interrupted(conn)
    finally:
        conn.close()


def repair_interrupted_runs(run_ids: list[int]) -> None:
    executor.repair(database.get_connection, run_ids)


def _drives(roles: dict) -> list[dict]:
    out = []
    for d in _answering_drives():
        root = d["path"]
        out.append({"root": root, "label": d.get("label") or root, "free": d.get("free_bytes") or 0,
                    "total": d.get("total_bytes") or 0, "drive_type": d.get("drive_type"),
                    "role": roles.get(root, "untouched")})
    return out


def _stored() -> dict:
    try:
        return json.loads(database.get_setting(SETTINGS_KEY, "") or "{}")
    except ValueError:
        return {}


def _system_root() -> str:
    sd = os.environ.get("SystemDrive")
    if sd:
        return sd.rstrip("\\") + "\\"
    home = safety.user_home()
    drive, _ = os.path.splitdrive(home)
    return (drive + "\\") if drive else "/"


def _sources(settings: dict) -> list[dict]:
    try:
        from content_search.rules import _shell_folders
        shell = _shell_folders()
    except Exception:
        shell = {}
    found = walk.source_folders(safety.user_home(), os.environ.get("OneDrive"), shell)
    chosen = settings.get("sources")
    for s in found:
        s["on"] = s["default_on"] if chosen is None else s["name"] in chosen
    return found


def _collections_for(paths: list[str]) -> dict:
    try:
        import content_search.api as cs
        store = cs.service().store
        out: dict[str, list[str]] = {}
        for i in range(0, len(paths), 800):
            chunk = paths[i:i + 800]
            for r in store.conn.execute(
                    f"""SELECT f.path, t.tag FROM files f JOIN file_tags t ON t.file_id=f.id
                        WHERE t.kind='collection' AND f.path IN ({','.join('?' * len(chunk))})
                        ORDER BY t.score DESC""", chunk):
                out.setdefault(r[0], []).append(r[1])
        return out
    except Exception:
        return {}


@router.get("/setup")
@work.reads("Looking at your drives")
def setup():
    settings = cfg.resolve(_stored())
    games = _games()
    suggested = planner.suggest_roles(
        [{"root": d["path"], "total": d.get("total_bytes"), "drive_type": d.get("drive_type")} for d in _answering_drives()],
        _system_root(), [g.get("install_path") or "" for g in games])
    roles = {**suggested, **(settings.get("drive_roles") or {})}
    drives = _drives(roles)
    for d in drives:
        mine = [g for g in games if planner.drive_for(g.get("install_path") or "", [d])]
        d["games"] = len(mine)
        d["games_bytes"] = sum(g.get("size_bytes") or 0 for g in mine)
        d["suggested_role"] = suggested.get(d["root"])
    return {"drives": drives, "roles": cfg.ROLES, "sources": _sources(settings), "settings": settings,
            "styles": [{"id": k, **{x: v[x] for x in ("name", "description")}} for k, v in cfg.STYLES.items()],
            "rule_presets": cfg.RULE_PRESETS, "layouts": {k: list(v) for k, v in cfg.LAYOUTS.items()},
            "layout_examples": cfg.LAYOUTS, "kinds": cfg.KIND_LABELS, "games_known": len(games)}


class SettingsBody(BaseModel):
    settings: dict
    style: Optional[str] = None


@router.post("/settings")
@work.reads("Working")
def save_settings(body: SettingsBody):
    s = cfg.resolve(body.settings, body.style)
    database.set_setting(SETTINGS_KEY, json.dumps(s))
    return s


def make_plan(settings: dict) -> dict:
    roles = settings.get("drive_roles") or {}
    games = _games()
    if not roles:
        roles = planner.suggest_roles(
            [{"root": d["path"], "total": d.get("total_bytes"), "drive_type": d.get("drive_type")} for d in _answering_drives()],
            _system_root(), [g.get("install_path") or "" for g in games])
    drives = _drives(roles)
    def usable(path: str) -> bool:
        return (planner.drive_for(path, drives) or {}).get("role") != "untouched"

    sources = [dict(s, kind="library") for s in _sources(settings) if s["on"] and usable(s["path"])]
    scan = settings.get("scan") or {}
    extra_left = []
    if scan.get("mode") == "deep":
        for d in drives:
            if d["role"] != "untouched" and os.path.isdir(d["root"]):
                sources.append({"name": d.get("label") or d["root"], "path": d["root"], "kind": "drive"})
    if scan.get("mode") in ("deep", "custom"):
        for f in scan.get("folders") or []:
            problem = None if os.path.isdir(f) else "not found"
            problem = problem or safety.user_scan_root_problem(f) or (None if usable(f) else "on a drive set to “Don't use”")
            if problem:
                extra_left.append({"path": f, "reason": problem})
            else:
                sources.append({"name": os.path.basename(f.rstrip("\\/")) or f, "path": f, "kind": "custom"})
    # Never look inside what is already organised, or inside one source from another.
    skip = [os.path.join(d["root"], settings["destination_folder"]) for d in drives]
    library_paths = [s["path"] for s in sources if s["kind"] == "library"]
    sw = settings["switches"]
    items, left = walk.collect(sources, sw.get("keep_folders_together", True), sw.get("use_photo_date", True),
                               [g.get("install_path") for g in games if g.get("install_path")],
                               private=settings.get("private_folders") or [], skip=skip + library_paths)
    left = extra_left + left
    cols = _collections_for([i["path"] for i in items if not i.get("unit") and i["kind"] == "documents"])
    libraries = {s["name"]: s["path"] for s in walk.source_folders(safety.user_home(), os.environ.get("OneDrive"))}
    plan = planner.build_plan(items, drives, settings, safety.user_home(), time.time(), cols, libraries,
                              left_alone=left)
    plan["games"] = planner.game_advice(games, drives)
    plan["sources"] = [{"name": s["name"], "path": s["path"]} for s in sources]
    plan["settings"] = settings
    return plan


class PlanBody(BaseModel):
    settings: Optional[dict] = None
    style: Optional[str] = None


@router.post("/plan")
@work.reads("Making a plan (nothing is moved yet)")
def plan(body: PlanBody):
    settings = cfg.resolve(body.settings if body.settings is not None else _stored(), body.style)
    p = make_plan(settings)
    pid = uuid.uuid4().hex
    with _plans_lock:
        now = time.time()
        for k in [k for k, v in _plans.items() if now - v["at"] > PLAN_TTL]:
            del _plans[k]
        _plans[pid] = {"at": now, "plan": p}
    changes = [o for o in p["ops"] if o["action"] != "keep"]
    return {"plan_id": pid, "summary": p["summary"], "games": p["games"], "sources": p["sources"],
            "left_alone": p["left_alone"][:200], "left_alone_count": len(p["left_alone"]),
            "preview": changes[:300], "changes": len(changes)}


@router.get("/plan/{plan_id}/ops")
def plan_ops(plan_id: str, action: Optional[str] = None, offset: int = 0, limit: int = 200):
    with _plans_lock:
        entry = _plans.get(plan_id)
    if not entry:
        raise HTTPException(404, "This preview has expired. Make a new one.")
    ops = entry["plan"]["ops"]
    if action:
        ops = [o for o in ops if o["action"] == action]
    limit = max(1, min(limit, 1000))
    return {"total": len(ops), "ops": ops[max(0, offset):max(0, offset) + limit]}


class ApplyBody(BaseModel):
    plan_id: str
    confirm: bool = False
    exclude: list[str] = Field(default_factory=list)   # source paths the user unticked


@router.post("/apply")
@work.reads("Starting")
def apply(body: ApplyBody):
    if not body.confirm:
        raise HTTPException(400, "Confirm first")
    with _plans_lock:
        entry = _plans.pop(body.plan_id, None)
    if not entry:
        raise HTTPException(404, "This preview has expired. Make a new one.")
    skip = set(body.exclude)
    ops = [o for o in entry["plan"]["ops"] if o["action"] in ("move", "recycle") and o["src"] not in skip]
    if not ops:
        raise HTTPException(400, "Nothing to do")
    try:
        run_id = runner().start(ops, entry["plan"]["summary"],
                                remove_empty=entry["plan"]["settings"]["switches"].get("remove_empty_folders", True))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"run_id": run_id, "operations": len(ops)}


@router.get("/status")
def status():
    return {**runner().state, "running": runner().running}


@router.post("/cancel")
@work.reads("Stopping")
def cancel():
    runner().cancel()
    return {"cancelled": True}


@router.get("/runs")
def runs():
    conn = database.get_connection()
    try:
        executor.ensure_tables(conn)
        rows = conn.execute("""SELECT r.id, r.created, r.finished, r.status, r.undone,
                                      SUM(o.status='done' AND o.action='move') AS moved,
                                      SUM(o.status='done' AND o.action='recycle') AS recycled,
                                      SUM(o.status='failed') AS failed, SUM(o.status='undone') AS undone_ops
                               FROM organiser_runs r LEFT JOIN organiser_ops o ON o.run_id = r.id
                               GROUP BY r.id ORDER BY r.id DESC LIMIT 20""").fetchall()
        return {"runs": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/runs/{run_id}/undo")
@work.reads("Starting")
def undo(run_id: int):
    try:
        runner().undo(run_id)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"undoing": run_id}


# ---------------------------------------------------------------------------
# What is filling the Windows drive
# ---------------------------------------------------------------------------

def _size_with_budget(path: str, seconds: float) -> tuple[int, bool]:
    deadline = time.monotonic() + seconds
    total = 0
    for dp, dirs, files in work.walk(path):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(dp, d))]
        for f in files:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
        if time.monotonic() > deadline:
            return total, False
    return total, True


@router.get("/system-drive")
@work.reads("Measuring the Windows drive")
def system_drive():
    root = _system_root()
    d = next((x for x in list_drives() if safety.normalize(x["path"]).rstrip("\\") == safety.normalize(root).rstrip("\\")), None)
    folders = []
    for s in walk.source_folders(safety.user_home(), os.environ.get("OneDrive"), _shell()):
        if not safety.normalize(s["path"]).startswith(safety.normalize(root).rstrip("\\") + "\\") and os.name == "nt":
            continue
        size, complete = _size_with_budget(s["path"], 1.5)
        folders.append({"name": s["name"], "path": s["path"], "bytes": size, "complete": complete})
    folders.sort(key=lambda f: -f["bytes"])
    return {"root": root, "free": (d or {}).get("free_bytes"), "total": (d or {}).get("total_bytes"),
            "folders": folders}


def _shell() -> dict:
    try:
        from content_search.rules import _shell_folders
        return _shell_folders()
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Moving Windows' Documents, Downloads... folders to the files drive
# ---------------------------------------------------------------------------

def _windows_folders() -> tuple[list[dict], dict]:
    settings = cfg.resolve(_stored())
    roles = settings.get("drive_roles") or {}
    if not roles:
        roles = planner.suggest_roles(
            [{"root": d["path"], "total": d.get("total_bytes"), "drive_type": d.get("drive_type")} for d in _answering_drives()],
            _system_root(), [g.get("install_path") or "" for g in _games()])
    files_drive = planner._target_drive(_drives(roles), "files")
    return known_folders.describe(files_drive, _system_root(), settings["destination_folder"],
                                  os.environ.get("OneDrive")), settings


@router.get("/windows-folders")
def windows_folders():
    folders, _ = _windows_folders()
    return {"folders": folders, "supported": os.name == "nt" or known_folders.backend["get"] is not known_folders._win_get}


class FoldersBody(BaseModel):
    names: list[str]
    confirm: bool = False


def _chosen(names: list[str]) -> list[dict]:
    folders, _ = _windows_folders()
    chosen = [f for f in folders if f["name"] in names and f["can_move"]]
    if not chosen:
        raise HTTPException(400, "None of these folders can be moved")
    return chosen


@router.post("/windows-folders/plan")
@work.reads("Looking at your Windows folders")
def windows_folders_plan(body: FoldersBody):
    p = known_folders.plan(_chosen(body.names))
    return {"items": p["items"], "bytes": p["bytes"], "left_alone": p["left_alone"],
            "folders": [o for o in p["ops"] if o["action"] == "relocate"]}


@router.post("/windows-folders/move")
@work.reads("Starting")
def windows_folders_move(body: FoldersBody):
    if not body.confirm:
        raise HTTPException(400, "Confirm first")
    p = known_folders.plan(_chosen(body.names))
    summary = {"kind": "windows_folders", "folders": body.names, "bytes": p["bytes"], "items": p["items"]}
    try:
        run_id = runner().start(p["ops"], summary, remove_empty=False)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"run_id": run_id, "operations": len(p["ops"])}
