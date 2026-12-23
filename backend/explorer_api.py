"""Routes for the file browser: transfers, undo, Recycle Bin, properties and
the Windows shell bridges."""

from __future__ import annotations

import os
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import explorer_ops as ops
import recycle_bin
import win_shell
import work

router = APIRouter(prefix="/explorer", tags=["explorer"], route_class=work.WorkRoute)


class TransferRequest(BaseModel):
    paths: list[str]
    destination: str
    mode: Literal["copy", "move"]
    conflict: Literal["replace", "skip", "keep_both"] = "keep_both"


class PlanRequest(BaseModel):
    paths: list[str]
    destination: str
    mode: Literal["copy", "move"]


class PathsRequest(BaseModel):
    paths: list[str]


class ClipboardRequest(BaseModel):
    paths: list[str]
    mode: Literal["copy", "cut"]


class VerbRequest(BaseModel):
    path: str
    verb: str


class RestoreRequest(BaseModel):
    ids: list[str]


class PathRequest(BaseModel):
    path: str


# -- transfers -------------------------------------------------------------

@router.post("/transfer/plan")
@work.reads("Looking at {destination}")
def transfer_plan(req: PlanRequest):
    return ops.plan_transfer(req.paths, req.destination, req.mode)


@router.post("/transfer")
@work.reads("Starting")
def transfer_start(req: TransferRequest):
    return ops.start_transfer(req.paths, req.destination, req.mode, req.conflict)


@router.get("/transfers")
def transfers():
    return {"jobs": ops.list_jobs()}


@router.get("/transfer/{job_id}")
def transfer_status(job_id: int):
    job = ops.get_job(job_id)
    if not job:
        raise HTTPException(404, "No such transfer")
    return job.public()


@router.post("/transfer/{job_id}/{action}")
@work.reads()
def transfer_control(job_id: int, action: Literal["pause", "resume", "cancel"]):
    try:
        return ops.control(job_id, action)
    except KeyError:
        raise HTTPException(404, "No such transfer")


# -- undo -----------------------------------------------------------------

@router.get("/undo")
def undo_peek():
    op = ops.last_undo()
    return {"label": op["label"] if op else None}


@router.post("/undo")
@work.changes("Undoing", safe="Please check the files you were putting back.")
def undo():
    return ops.undo_last(restore_from_bin=lambda paths, since: recycle_bin.restore_paths(paths, since))


# -- Recycle Bin -----------------------------------------------------------

@router.get("/recycle-bin")
@work.reads("Opening the Recycle Bin")
def recycle_bin_list():
    items = recycle_bin.list_items()
    return {"items": items[:5000], "count": len(items), "bytes": sum(i["size_bytes"] for i in items),
            "supported": os.name == "nt"}


@router.post("/recycle-bin/restore")
@work.changes("Putting items back from the Recycle Bin", safe="What was not put back is still in the Recycle Bin.")
def recycle_bin_restore(req: RestoreRequest):
    return recycle_bin.restore(req.ids)


# -- what is it (asked by the window's own process, which never looks itself) -----

@router.post("/what")
@work.reads()
def what(req: PathsRequest):
    """'folder', 'file' or None (not there) for each path."""
    def one(p: str):
        work.check()
        return "folder" if os.path.isdir(p) else "file" if os.path.lexists(p) else None
    return {"what": [one(p) for p in req.paths[:1000]]}


# -- properties ------------------------------------------------------------

@router.get("/properties")
@work.reads("Measuring {path}")
def item_properties(path: str):
    try:
        return ops.properties(path)
    except FileNotFoundError:
        raise HTTPException(404, "That item is no longer there")
    except OSError as e:
        raise HTTPException(403, str(e))


@router.post("/windows-properties")
@work.reads("Asking Windows")
def windows_properties(req: PathRequest):
    try:
        return win_shell.show_properties(req.path)
    except OSError as e:
        raise HTTPException(500, str(e))


# -- Windows clipboard and shell actions ------------------------------------

@router.get("/clipboard")
def clipboard_read():
    try:
        return win_shell.read_clipboard()
    except (OSError, ValueError) as e:
        return {"paths": [], "mode": "copy", "supported": True, "error": str(e)}


@router.post("/clipboard")
@work.reads("Asking Windows")
def clipboard_write(req: ClipboardRequest):
    try:
        return win_shell.write_clipboard(req.paths, req.mode)
    except (OSError, ValueError) as e:
        return {"ok": False, "error": str(e)}


@router.get("/shell-verbs")
@work.reads("Asking Windows")
def shell_verbs(path: str):
    try:
        return {"verbs": win_shell.list_verbs(path)}
    except (OSError, ValueError) as e:
        return {"verbs": [], "error": str(e)}


@router.post("/shell-verb")
@work.reads("Asking Windows")
def shell_verb(req: VerbRequest):
    try:
        return win_shell.run_verb(req.path, req.verb)
    except FileNotFoundError:
        raise HTTPException(404, "That item is no longer there")
    except PermissionError as e:
        raise HTTPException(403, str(e))
