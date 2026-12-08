"""
Reading text in photos and scanned PDFs with Windows' own OCR engine
(Windows.Media.Ocr, through the PyWinRT projections).

Why this engine: it ships with Windows 10/11, needs no model download, and
uses the OCR language packs already installed with the user's display
languages. Everything runs on the PC.

On Linux (CI) or if the packages are missing, ``status()`` says why and the
indexer simply records "OCR unavailable" for images.
"""

from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

OCR_TIMEOUT_S = 20.0
_engine = None
_worker: Optional[ThreadPoolExecutor] = None
_worker_lock = threading.Lock()
_status_cache: Optional[dict] = None


def _load():
    from winrt.windows.media.ocr import OcrEngine  # noqa: F401
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat  # noqa: F401
    import winrt.windows.foundation  # noqa: F401  (async operation types)
    return OcrEngine


def status() -> dict:
    """{"available": bool, "reason": str, "languages": [...]}. Cached."""
    global _status_cache, _engine
    if _status_cache is not None:
        return _status_cache
    if sys.platform != "win32":
        _status_cache = {"available": False, "reason": "Windows OCR only exists on Windows", "languages": []}
        return _status_cache
    try:
        _status_cache = _ocr_thread().submit(_probe).result(timeout=30)
    except Exception as exc:  # packages missing or WinRT not usable
        _status_cache = {"available": False, "languages": [],
                         "reason": f"Windows OCR could not start ({exc.__class__.__name__}: {exc})"}
    return _status_cache


def _probe() -> dict:
    """Runs on the OCR thread: create the engine there, where it will be used."""
    global _engine
    OcrEngine = _load()
    langs = [lang.display_name for lang in OcrEngine.available_recognizer_languages]
    _engine = OcrEngine.try_create_from_user_profile_languages()
    if _engine is None:
        return {"available": False, "languages": langs,
                "reason": "No OCR language pack is installed (Settings > Time & language > Language)."}
    return {"available": True, "reason": "", "languages": langs,
            "language": _engine.recognizer_language.display_name}


def _init_apartment() -> None:
    try:
        import winrt.runtime as rt
        rt.init_apartment(rt.MTA)
    except Exception:
        pass  # already initialised on this thread


def _ocr_thread() -> ThreadPoolExecutor:
    """One dedicated thread in a multi-threaded COM apartment.

    Waiting for a WinRT async result is not allowed on a single-threaded
    apartment thread (which the calling thread may already be), and one
    thread also keeps OCR to one image at a time.
    """
    global _worker
    with _worker_lock:
        if _worker is None:
            _worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr",
                                         initializer=_init_apartment)
        return _worker


def recognize(image) -> str:
    """OCR one PIL image. Raises if OCR is unavailable."""
    if not status()["available"]:
        raise RuntimeError(status()["reason"])
    gray = image.convert("L")
    return _ocr_thread().submit(_recognize_gray, gray).result(timeout=OCR_TIMEOUT_S + 5)


def _recognize_gray(gray) -> str:
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat
    from winrt.windows.media.ocr import OcrEngine

    limit = int(OcrEngine.max_image_dimension or 10000)
    if max(gray.size) > limit:
        gray.thumbnail((limit, limit))
    bitmap = SoftwareBitmap.create_copy_from_buffer(gray.tobytes(), BitmapPixelFormat.GRAY8,
                                                    gray.width, gray.height)
    op = _engine.recognize_async(bitmap)
    op.wait(OCR_TIMEOUT_S)
    result = op.get()
    return "\n".join(line.text for line in result.lines)


def get_ocr(enabled: bool) -> Optional[Callable]:
    """The OCR callable the extractors use, or None when it is off or unavailable."""
    if not enabled or not status()["available"]:
        return None
    return recognize
