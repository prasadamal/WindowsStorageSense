"""HTTP routes for the archive manager (all need the API token)."""

from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import archive_engine as ae
import work
from auth import sign_path
from tools import ToolMissing

router = APIRouter(route_class=work.WorkRoute)


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, ToolMissing):
        return HTTPException(503, str(exc))
    if isinstance(exc, ae.ArchiveError):
        return HTTPException(422, {"message": str(exc), "needs_password": exc.needs_password})
    return HTTPException(422, {"message": str(exc), "needs_password": False})


def _archive(path: str) -> str:
    if not path or not os.path.isabs(path) or not os.path.isfile(path):
        raise HTTPException(404, "Archive not found")
    return path


class ListRequest(BaseModel):
    path: str
    password: Optional[str] = None


@router.post("/archive/list")
@work.reads("Opening {path}")
def list_archive(req: ListRequest):
    try:
        return ae.list_archive(_archive(req.path), req.password)
    except HTTPException:
        raise
    except Exception as exc:
        raise _fail(exc)


class ExtractRequest(BaseModel):
    path: str
    dest: Optional[str] = None  # default: a folder named after the archive, next to it
    items: Optional[list[str]] = None
    password: Optional[str] = None
    overwrite: str = "rename"


@router.post("/archive/extract")
@work.reads("Starting")
def extract(req: ExtractRequest):
    path = _archive(req.path)
    dest = req.dest or ae.default_extract_folder(path)
    try:
        job = ae.extract(path, dest, items=req.items, password=req.password, overwrite=req.overwrite)
    except Exception as exc:
        raise _fail(exc)
    return job.to_dict()


class IntegrityRequest(BaseModel):
    path: str
    password: Optional[str] = None


@router.post("/archive/test")
@work.reads("Starting")
def integrity(req: IntegrityRequest):
    try:
        return ae.test_archive(_archive(req.path), req.password).to_dict()
    except Exception as exc:
        raise _fail(exc)


class CreateRequest(BaseModel):
    paths: list[str]
    archive_path: str
    format: str = "zip"
    level: int = Field(5, ge=0, le=9)
    password: Optional[str] = None
    encrypt_names: bool = True


@router.post("/archive/create")
@work.reads("Starting")
def create(req: CreateRequest):
    if not os.path.isabs(req.archive_path):
        raise HTTPException(400, "An absolute archive path is required")
    try:
        return ae.create(req.paths, req.archive_path, fmt=req.format, level=req.level,
                         password=req.password, encrypt_names=req.encrypt_names).to_dict()
    except Exception as exc:
        raise _fail(exc)


@router.get("/archive/jobs/{job_id}")
def job_status(job_id: str):
    job = ae.get_job(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    return job.to_dict()


@router.post("/archive/jobs/{job_id}/cancel")
@work.reads()
def job_cancel(job_id: str):
    job = ae.get_job(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    job.cancel()
    return {"success": True}


class PreviewRequest(BaseModel):
    path: str
    item: str
    password: Optional[str] = None


@router.post("/archive/preview")
@work.reads("Opening {item}")
def preview(req: PreviewRequest):
    """Extract one entry to a temporary folder so a viewer can open it."""
    try:
        extracted = ae.extract_for_preview(_archive(req.path), req.item, req.password)
    except HTTPException:
        raise
    except Exception as exc:
        raise _fail(exc)
    return {"path": extracted, "signed": sign_path(extracted)}
