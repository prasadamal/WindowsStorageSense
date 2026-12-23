"""
Moving Windows' own Documents, Downloads, Pictures, Videos and Music folders
to another drive, the way File Explorer's "Properties > Location > Move" does.

After the move, the folders still appear as Documents, Downloads... everywhere
(File Explorer, Save dialogs, every app), but they live on the files drive, so
new downloads and documents no longer fill C.

How it is done here, carefully:
1. Everything inside the old folder is moved into the new one (same journal,
   byte-for-byte check across drives, Undo) as ordinary organiser operations.
2. Only if every item moved does Windows get told the new location
   (SHSetKnownFolderPath). If something was in use, the location is left
   alone and the result says what to close; Undo puts things back.
3. Undo tells Windows the old location again, then moves everything back.

Folders kept by OneDrive are not touched (OneDrive's own settings move them).
Links/junctions and desktop.ini are left behind (Windows recreates them).
"""

from __future__ import annotations

import os
from typing import Callable, Optional

import safety
import work

# Known folder IDs (KNOWNFOLDERID)
FOLDER_IDS = {
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
}
# Where each one goes under "My Files" (matches the organiser's layouts, so
# sorted photos end up inside Pictures, sorted documents inside Documents...).
TARGET_NAMES = {"Documents": "Documents", "Downloads": "Downloads", "Pictures": "Photos",
                "Videos": "Videos", "Music": "Music"}
LEAVE_BEHIND = {"desktop.ini", "thumbs.db"}


def _guid(text: str):
    import ctypes
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                    ("Data4", ctypes.c_ubyte * 8)]
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def _win_get(name: str) -> Optional[str]:
    import ctypes
    from ctypes import wintypes
    out = wintypes.LPWSTR()
    g = _guid(FOLDER_IDS[name])
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) != 0:
        return None
    try:
        return out.value
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def _win_set(name: str, path: str) -> None:
    import ctypes
    g = _guid(FOLDER_IDS[name])
    hr = ctypes.windll.shell32.SHSetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.c_wchar_p(path))
    if hr != 0:
        raise OSError(f"Windows refused to change the {name} location (error {hr & 0xFFFFFFFF:#x})")
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)   # SHCNE_ASSOCCHANGED: refresh Explorer


# Swappable for tests (and non-Windows development).
backend: dict[str, Callable] = {"get": _win_get, "set": _win_set}


def current(name: str) -> Optional[str]:
    if os.name != "nt" and backend["get"] is _win_get:
        return None
    try:
        return backend["get"](name)
    except Exception:
        return None


def set_location(name: str, path: str) -> None:
    if name not in FOLDER_IDS:
        raise ValueError(name)
    backend["set"](name, path)


def describe(files_drive: Optional[dict], system_root: str, destination: str, onedrive: Optional[str]) -> list[dict]:
    """Each Windows folder: where it is, where it would go, and whether it can move."""
    out = []
    sysn = safety.normalize(system_root).rstrip("\\")
    for name in FOLDER_IDS:
        path = current(name)
        item = {"name": name, "path": path, "target": None, "can_move": False, "reason": None}
        if not path or not os.path.isdir(path):
            item["reason"] = "not found"
        elif onedrive and safety.normalize(path).startswith(safety.normalize(onedrive).rstrip("\\") + "\\"):
            item["reason"] = "kept by OneDrive: change it in OneDrive's settings (Backup > Manage backup)"
        elif not safety.normalize(path).startswith(sysn + "\\"):
            item["reason"] = "already off the Windows drive"
        elif files_drive is None:
            item["reason"] = "give another drive the job “My files” first"
        else:
            item["target"] = os.path.join(files_drive["root"], destination, TARGET_NAMES[name])
            item["can_move"] = True
        out.append(item)
    return out


def _link(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == 0xA0000003
    except OSError:
        return True


def plan(folders: list[dict]) -> dict:
    """Operations for the chosen folders: every item inside moves, then the location changes."""
    ops, left = [], []
    for f in folders:
        old, new = f["path"], f["target"]
        taken = set(os.listdir(new)) if os.path.isdir(new) else set()
        try:
            entries = list(os.scandir(old))
        except OSError as exc:
            left.append({"path": old, "reason": str(exc)})
            continue
        for e in entries:
            if e.name.casefold() in LEAVE_BEHIND or _link(e):
                continue
            is_dir = e.is_dir(follow_symlinks=False)
            name = e.name
            if name in taken:    # something with that name is already there: never mix or replace
                stem, ext = (name, "") if is_dir else os.path.splitext(name)
                n = 2
                while f"{stem} ({n}){ext}" in taken:
                    n += 1
                name = f"{stem} ({n}){ext}"
            taken.add(name)
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            size = st.st_size
            if is_dir:
                size = 0
                for dp, dirs, files in work.walk(e.path):
                    dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(dp, d))]
                    for fn in files:
                        try:
                            size += os.lstat(os.path.join(dp, fn)).st_size
                        except OSError:
                            pass
            ops.append({"action": "move", "src": e.path, "dst": os.path.join(new, name), "size": size,
                        "mtime": st.st_mtime, "unit": is_dir, "source_root": old, "name": e.name,
                        "kind": "folder" if is_dir else "file"})
        ops.append({"action": "relocate", "src": old, "dst": new, "size": 0, "mtime": None, "unit": True,
                    "source_root": "known:" + f["name"], "name": f["name"], "kind": "location"})
    return {"ops": ops, "left_alone": left,
            "bytes": sum(o["size"] for o in ops), "items": sum(1 for o in ops if o["action"] == "move")}
