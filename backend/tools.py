"""
Locate the external programs the viewers rely on: FFmpeg (ffmpeg, ffprobe)
and 7-Zip (7z).

The installer ships pinned builds of both (see scripts/fetch-tools.py). They
are looked for, in order, in:

1. the folder named by WSS_TOOLS_DIR (Electron sets it to resources/tools);
2. a ``tools`` folder next to the backend (development checkout, or the
   PyInstaller bundle's parent folder);
3. the PATH, and for 7-Zip its usual install folder.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

IS_WINDOWS = sys.platform == "win32"

_ALIASES = {
    "ffmpeg": ("ffmpeg",),
    "ffprobe": ("ffprobe",),
    "7z": ("7z", "7zz", "7za"),
}


def _search_dirs() -> list[Path]:
    dirs: list[Path] = []
    env = os.environ.get("WSS_TOOLS_DIR")
    if env:
        dirs.append(Path(env))
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    dirs += [here / "tools", here.parent / "tools"]
    return dirs


def _exe(name: str) -> str:
    return name + ".exe" if IS_WINDOWS else name


@lru_cache(maxsize=None)
def find_tool(name: str) -> Optional[str]:
    """Absolute path of tool *name* ("ffmpeg", "ffprobe" or "7z"), or None."""
    names = _ALIASES.get(name, (name,))
    for d in _search_dirs():
        for n in names:
            candidate = d / _exe(n)
            if candidate.is_file():
                return str(candidate)
    for n in names:
        found = shutil.which(n)
        if found:
            return found
    if IS_WINDOWS and name == "7z":
        for base in (os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles")):
            if base:
                candidate = Path(base) / "7-Zip" / "7z.exe"
                if candidate.is_file():
                    return str(candidate)
    return None


def require_tool(name: str) -> str:
    path = find_tool(name)
    if not path:
        raise ToolMissing(name)
    return path


class ToolMissing(RuntimeError):
    def __init__(self, name: str):
        super().__init__(f"{name} was not found. Reinstall the app, or install {name} and add it to PATH.")
        self.tool = name


def no_window_flags() -> int:
    """creationflags that keep a console window from flashing up on Windows."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0


def tool_status() -> dict:
    return {name: find_tool(name) for name in ("ffmpeg", "ffprobe", "7z")}
