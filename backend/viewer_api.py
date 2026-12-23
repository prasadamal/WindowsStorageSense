"""
HTTP routes for the built-in viewers (player, image, PDF, text).

GET routes under /view/ take the file as ``p`` and accept either the API
token header or a signed URL for that file (see auth.py), because <video>,
<img> and pdf.js cannot send custom headers.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Optional

import anyio
from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel

import image_engine as img
import media_engine as me
import work
from auth import sign_path
from file_kinds import kind_of, media_type, natural_key
from tools import ToolMissing, tool_status

router = APIRouter(route_class=work.WorkRoute)

# Served files must never be interpreted as a page by the UI's origin.
SAFE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox",
    "Cache-Control": "private, max-age=300",
}
# The file itself: always revalidated (ETag / Last-Modified), so an edited file shows up at once.
FILE_HEADERS = {**SAFE_HEADERS, "Cache-Control": "no-cache"}
TEXT_PREVIEW_LIMIT = 4 * 1024 * 1024


def _existing_file(p: str) -> str:
    if not p or not os.path.isabs(p):
        raise HTTPException(400, "An absolute file path is required")
    if not os.path.isfile(p):
        raise HTTPException(404, "File not found")
    return p


def _media_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ToolMissing):
        return HTTPException(503, str(exc))
    return HTTPException(422, str(exc))


# ---------------------------------------------------------------------------
# Signing and general info
# ---------------------------------------------------------------------------

class SignRequest(BaseModel):
    paths: list[str]


@router.post("/view/sign")
@work.reads()
def sign(req: SignRequest):
    """Signed query strings for files the UI wants to load in media elements."""
    return {"signed": {p: sign_path(p) for p in req.paths[:5000] if p and os.path.isabs(p)}}


@router.get("/view/capabilities")
def capabilities():
    tools = tool_status()
    caps = {"tools": {k: bool(v) for k, v in tools.items()},
            "heif": img.HAS_HEIF, "raw": img.HAS_RAW, "platform": sys.platform}
    if tools["ffmpeg"]:
        try:
            caps.update(me.capabilities())
        except Exception as exc:  # pragma: no cover
            caps["media_error"] = str(exc)
    return caps


@router.get("/view/info")
@work.reads("Opening {p}")
def info(p: str):
    path = _existing_file(p)
    st = os.stat(path)
    return {"path": path, "name": os.path.basename(path), "kind": kind_of(path),
            "size": st.st_size, "modified": st.st_mtime, "signed": sign_path(path)}


class SiblingsRequest(BaseModel):
    path: str
    kinds: Optional[list[str]] = None


@router.post("/view/siblings")
@work.reads("Looking at the folder")
def siblings(req: SiblingsRequest):
    """Files of the same kind in the same folder, in natural order (the playlist)."""
    folder = os.path.dirname(req.path)
    wanted = set(req.kinds or [kind_of(req.path)])
    try:
        entries = [e for e in os.scandir(folder) if e.is_file()]
    except OSError as exc:
        raise HTTPException(404, str(exc))
    items = []
    for e in sorted(entries, key=lambda e: natural_key(e.name)):
        if kind_of(e.path) in wanted:
            try:
                st = e.stat()
            except OSError:
                continue
            items.append({"path": e.path, "name": e.name, "size": st.st_size,
                          "modified": st.st_mtime, "kind": kind_of(e.path), "signed": sign_path(e.path)})
    return {"folder": folder, "items": items[:5000]}


@router.get("/view/file")
def file(p: str):
    """The file itself, with byte-range support (direct playback, images, PDFs)."""
    path = _existing_file(p)
    return FileResponse(path, media_type=media_type(path), headers=FILE_HEADERS,
                        content_disposition_type="inline")


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------

@router.get("/view/probe")
@work.reads("Opening {p}")
def probe(p: str):
    path = _existing_file(p)
    try:
        data = me.probe(path)
    except Exception as exc:
        raise _media_error(exc)
    for sub in data["external_subtitles"]:
        sub["signed"] = sign_path(sub["path"])
    return data


@router.get("/view/keyframe")
def keyframe(p: str, t: float = Query(0.0, ge=0)):
    path = _existing_file(p)
    try:
        return {"start": me.keyframe_at_or_before(path, t)}
    except Exception as exc:
        raise _media_error(exc)


@router.get("/view/stream")
async def stream(
    p: str,
    mode: str = "remux",
    start: float = Query(0.0, ge=0),
    v: Optional[int] = None,
    a: Optional[int] = None,
    burn: Optional[int] = None,
    max_height: Optional[int] = Query(None, ge=144, le=4320),
):
    """Fragmented MP4 made on the fly by FFmpeg (remux, transcode or audio)."""
    # Never look at the file here on the server's own loop: on a drive that has
    # gone away that one question would stop every other request.
    def prepare():
        path = _existing_file(p)
        try:
            args, mtype = me.build_stream_command(
                path, mode=mode, start=start, video_ord=v, audio_ord=a, burn_sub_ord=burn, max_height=max_height)
            return me.StreamProcess(args), mtype
        except Exception as exc:
            raise _media_error(exc)
    proc, mtype = await work.call(prepare, label="Opening the video", path=p, media=True)

    first = await anyio.to_thread.run_sync(proc.read, 64 * 1024, abandon_on_cancel=True)
    if not first:
        detail = proc.error_text() or "FFmpeg produced no output"
        proc.stop()
        raise HTTPException(422, detail)

    async def body():
        try:
            yield first
            while True:
                chunk = await anyio.to_thread.run_sync(proc.read, abandon_on_cancel=True)
                if not chunk:
                    break
                yield chunk
        finally:
            await run_in_threadpool(proc.stop)

    return StreamingResponse(body(), media_type=mtype,
                             headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/view/subtitles/embedded")
def embedded_subtitles(p: str, index: int = Query(..., ge=0)):
    path = _existing_file(p)
    try:
        vtt = me.embedded_subtitle_vtt(path, index)
    except Exception as exc:
        raise _media_error(exc)
    if vtt is None:
        return JSONResponse({"status": "extracting"}, status_code=202)
    return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")


@router.get("/view/subtitles/file")
def subtitle_file(p: str):
    path = _existing_file(p)
    try:
        return PlainTextResponse(me.subtitle_file_vtt(path), media_type="text/vtt; charset=utf-8")
    except Exception as exc:
        raise _media_error(exc)


@router.get("/view/thumb")
def thumb(p: str, t: float = Query(0.0, ge=0), w: int = Query(256, ge=32, le=1920)):
    """Thumbnail: a video frame at t seconds, or a downscaled image."""
    path = _existing_file(p)
    kind = kind_of(path)
    try:
        if kind == "video":
            data = me.video_thumbnail(path, t, w)
        elif kind == "image":
            data = img.thumbnail(path, w)
        elif kind == "audio":
            art = me.cover_art(path)
            if not art:
                raise HTTPException(404, "No cover art")
            return Response(art[0], media_type=art[1], headers=SAFE_HEADERS)
        else:
            raise HTTPException(415, "No thumbnail for this file type")
    except HTTPException:
        raise
    except Exception as exc:
        raise _media_error(exc)
    return Response(data, media_type="image/jpeg", headers=SAFE_HEADERS)


@router.get("/view/cover")
def cover(p: str):
    path = _existing_file(p)
    try:
        art = me.cover_art(path)
    except Exception as exc:
        raise _media_error(exc)
    if not art:
        raise HTTPException(404, "No cover art")
    return Response(art[0], media_type=art[1], headers=SAFE_HEADERS)


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------

@router.get("/view/image")
def image(p: str, page: int = Query(0, ge=0), max: Optional[int] = Query(None, ge=64, le=16384)):
    """Any supported image as JPEG/PNG (the UI loads native formats via /view/file)."""
    path = _existing_file(p)
    try:
        data, mtype = img.render(path, page=page, max_side=max)
    except Exception as exc:
        raise _media_error(exc)
    return Response(data, media_type=mtype, headers=SAFE_HEADERS)


@router.get("/view/image/meta")
def image_meta(p: str):
    path = _existing_file(p)
    return img.metadata(path)


# ---------------------------------------------------------------------------
# Text / code
# ---------------------------------------------------------------------------

@router.get("/view/text")
@work.reads("Opening {p}")
def text(p: str):
    path = _existing_file(p)
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        data = f.read(TEXT_PREVIEW_LIMIT)
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise HTTPException(415, "This looks like a binary file, not text")
    return {"text": me._decode_text(data), "size": size, "truncated": size > TEXT_PREVIEW_LIMIT}


# ---------------------------------------------------------------------------
# Windows shell actions
# ---------------------------------------------------------------------------

class PathRequest(BaseModel):
    path: str


@router.post("/view/print")
@work.reads("Printing")
def print_file(req: PathRequest):
    """Print with the program Windows uses for this file type."""
    path = _existing_file(req.path)
    if sys.platform != "win32":
        raise HTTPException(501, "Printing is only available on Windows")
    try:
        os.startfile(path, "print")  # type: ignore[attr-defined]
    except OSError as exc:
        raise HTTPException(422, f"No program is set up to print this file type ({exc})")
    return {"success": True}


@router.post("/view/wallpaper")
@work.reads("Setting the wallpaper")
def set_wallpaper(req: PathRequest):
    """Set an image as the desktop background (converted to JPEG if needed)."""
    path = _existing_file(req.path)
    if sys.platform != "win32":
        raise HTTPException(501, "Only available on Windows")
    if kind_of(path) != "image":
        raise HTTPException(415, "Not an image")
    import ctypes
    from pathlib import Path
    from safety import app_data_dir

    target = path
    if os.path.splitext(path)[1].lower() not in (".jpg", ".jpeg", ".png", ".bmp"):
        data, mtype = img.render(path)
        target = str(Path(app_data_dir()) / ("wallpaper" + (".png" if mtype == "image/png" else ".jpg")))
        with open(target, "wb") as f:
            f.write(data)
    SPI_SETDESKWALLPAPER, SPIF_UPDATEINIFILE, SPIF_SENDCHANGE = 20, 0x01, 0x02
    ok = ctypes.windll.user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, target,
                                                    SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    if not ok:
        raise HTTPException(422, "Windows refused to change the wallpaper")
    return {"success": True}


@router.post("/view/reveal")
@work.reads("Opening File Explorer")
def reveal(req: PathRequest):
    """Show the file selected in File Explorer."""
    path = _existing_file(req.path)
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        return {"success": True}
    raise HTTPException(501, "Only available on Windows")
