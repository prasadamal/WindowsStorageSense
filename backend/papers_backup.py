"""
"Back up my important papers": one password-protected archive of the files in
chosen Smart Collections (Tax, IDs, Insurance...), saved wherever you like
(a USB drive, another drive, a cloud-synced folder).

* 7-Zip, AES-256, file names encrypted too (-mhe): without the password nobody
  can even see what is inside.
* Folder structure is kept (paths without the drive letter), so restoring
  puts each file back in a recognisable place.
* The password is never stored or logged. Only the date, place and counts of
  the last backup are remembered.
* Read-only for your files: they are only read into the archive.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import archive_engine as ae
import database
import safety
import work

router = APIRouter(prefix="/backup", route_class=work.WorkRoute)
META_KEY = "papers_backup_last"
MIN_PASSWORD = 8
DEFAULT_COLLECTIONS = ("Tax", "IDs & Certificates", "Insurance", "Money & Bank", "Home & Property",
                       "Medical", "Education", "Work & Career", "Legal & Government", "Vehicle")


def _store():
    import content_search.api as cs
    return cs.service().store


def files_in(collections: list[str]) -> list[dict]:
    """Files (still on disk) in any of the given collections."""
    if not collections:
        return []
    marks = ",".join("?" * len(collections))
    rows = _store().conn.execute(
        f"""SELECT DISTINCT f.path, f.size, f.status FROM files f JOIN file_tags t ON t.file_id = f.id
            WHERE t.kind='collection' AND t.tag IN ({marks}) ORDER BY f.path""", collections).fetchall()
    return [{"path": r[0], "size": r[1], "cloud_only": r[2] == "cloud_only"} for r in rows if os.path.isfile(r[0])]


def collection_sizes() -> list[dict]:
    try:
        rows = _store().conn.execute(
            """SELECT t.tag, COUNT(*), COALESCE(SUM(f.size), 0) FROM file_tags t JOIN files f ON f.id=t.file_id
               WHERE t.kind='collection' GROUP BY t.tag ORDER BY t.tag""").fetchall()
    except Exception:
        return []
    return [{"name": r[0], "count": r[1], "bytes": r[2], "default": r[0] in DEFAULT_COLLECTIONS} for r in rows]


def archive_name(now: Optional[datetime] = None) -> str:
    return f"Important papers {(now or datetime.now()).strftime('%Y-%m-%d')}.7z"


def password_problem(password: str) -> Optional[str]:
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if password.isdigit() and len(password) < 12:
        return "Only numbers is too easy to guess. Mix in some letters, or use 12+ digits."
    if len(set(password)) < 4:
        return "Use more different characters."
    return None


def _last() -> dict:
    try:
        return json.loads(database.get_setting(META_KEY, "") or "{}")
    except ValueError:
        return {}


def build_args(list_file: str, target: str) -> list[str]:
    # -i@list: the file list must be a switch, because nothing after "--" is read as a switch or @list.
    # A bare -p makes 7-Zip read the password from standard input (written by
    # archive_engine.Job), so it never shows in the process list.
    args = ["a", "-t7z", "-p", "-sccUTF-8", "-mhe=on", "-mx=5", "-spf2", "-scsUTF-8", "-i@" + list_file,
            "-bsp1", "-bso1", "-bse2"]
    if ae.IS_WINDOWS:
        args.append("-ssw")   # include files that are open in other programs
    return args + ["--", target]


class BackupRequest(BaseModel):
    collections: list[str] = Field(..., min_length=1)
    dest_folder: str
    password: str = Field(..., max_length=200)


@router.get("/papers")
@work.reads("Looking at your papers")
def info():
    from scanner import list_drives
    removable = [{"root": d["path"], "label": d.get("label") or d["path"], "free": d.get("free_bytes")}
                 for d in list_drives() if d.get("drive_type") == "Removable"]
    cols = collection_sizes()
    return {"collections": cols, "last": _last(), "removable": removable,
            "indexed": bool(cols), "archive_name": archive_name()}


@router.post("/papers")
@work.reads("Starting the backup")
def start(req: BackupRequest):
    problem = password_problem(req.password)
    if problem:
        raise HTTPException(400, problem)
    dest = req.dest_folder
    if not dest or not os.path.isabs(dest) or not os.path.isdir(dest):
        raise HTTPException(400, "Choose a folder that exists")
    reason = safety.check_destination(dest)
    if reason:
        raise HTTPException(400, f"Can't save there: {reason}")
    files = [f for f in files_in(req.collections) if not f["cloud_only"]]
    if not files:
        raise HTTPException(400, "There are no files in those collections yet")
    total = sum(f["size"] for f in files)
    try:
        import shutil
        if shutil.disk_usage(dest).free < total + 50 * 1024 * 1024:
            raise HTTPException(400, "Not enough free space in that folder's drive")
    except OSError:
        pass
    target = ae.unique_path(os.path.join(dest, archive_name()))
    fd, list_file = tempfile.mkstemp(prefix="wss-backup-", suffix=".txt", dir=safety.app_data_dir()
                                     if os.path.isdir(safety.app_data_dir()) else None)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(f["path"] for f in files))
    try:
        job = ae._register(ae.Job("create", build_args(list_file, target),
                                  result={"archive": target, "files_planned": len(files), "bytes": total},
                                  password=req.password))
    except Exception as exc:
        os.remove(list_file)
        raise HTTPException(503, str(exc))

    def finish():
        ae.wait_job(job, timeout=6 * 3600)
        try:
            os.remove(list_file)          # the list of names is not left behind
        except OSError:
            pass
        if job.status == "done":
            same = safety.normalize(os.path.splitdrive(target)[0] or "/") == \
                safety.normalize(os.path.splitdrive(files[0]["path"])[0] or "/")
            database.set_setting(META_KEY, json.dumps({
                "at": time.time(), "archive": target, "files": len(files), "bytes": total,
                "collections": req.collections, "same_drive": same}))
    threading.Thread(target=finish, daemon=True).start()
    return {"job": job.to_dict(), "files": len(files), "bytes": total, "archive": target}


@router.get("/job/{job_id}")
def job_status(job_id: str):
    job = ae.get_job(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    return job.to_dict()
