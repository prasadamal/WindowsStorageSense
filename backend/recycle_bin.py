"""
Read and restore the Windows Recycle Bin.

Each deleted item is a pair in <drive>:\\$Recycle.Bin\\<user SID>\\:
``$I<id><ext>`` (original path, size, time deleted) and ``$R<id><ext>`` (the
item itself). Restoring moves the ``$R`` item back and removes its ``$I``
record, which is what File Explorer does. Only the current user's folder can
be read; other users' folders are refused by Windows and skipped.

This module never deletes anything permanently: there is no "empty" here.
"""

from __future__ import annotations

import os
import string
import struct
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import drives
from safety import check_destination

_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def parse_info(data: bytes) -> Optional[dict]:
    """Parse a $I record. Returns {original, size, deleted_at} or None."""
    if len(data) < 24:
        return None
    version, size, filetime = struct.unpack_from("<qqq", data, 0)
    if version == 1:
        raw = data[24:24 + 520]
    elif version == 2:
        if len(data) < 28:
            return None
        (chars,) = struct.unpack_from("<i", data, 24)
        raw = data[28:28 + chars * 2]
    else:
        return None
    original = raw.decode("utf-16-le", errors="replace").split("\x00", 1)[0]
    if not original:
        return None
    try:
        deleted = (_EPOCH + timedelta(microseconds=filetime / 10)).timestamp()
    except (OverflowError, ValueError):
        deleted = 0.0
    return {"original": original, "size": size, "deleted_at": deleted}


def build_info(original: str, size: int, deleted_at: float) -> bytes:
    """A version 2 $I record (used by tests)."""
    filetime = int((datetime.fromtimestamp(deleted_at, timezone.utc) - _EPOCH).total_seconds() * 10_000_000)
    name = original + "\x00"
    return struct.pack("<qqqi", 2, size, filetime, len(name)) + name.encode("utf-16-le")


def _can_have_bin(letter: str) -> bool:
    """Network drives have no Recycle Bin, and asking one that is gone takes a
    minute. The drive type comes from Windows itself, not from the drive."""
    import ctypes
    kind = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(f"{letter}:\\"))
    return kind in (2, 3) and drives.answers(f"{letter}:")       # removable or fixed


def bin_folders(roots: Optional[Iterable[str]] = None) -> list[str]:
    """The current user's Recycle Bin folders, one per drive."""
    if roots is None:
        if os.name != "nt":
            return []
        roots = [f"{d}:\\$Recycle.Bin" for d in string.ascii_uppercase
                 if _can_have_bin(d) and os.path.isdir(f"{d}:\\$Recycle.Bin")]
    folders = []
    for root in roots:
        try:
            subs = list(os.scandir(root))
        except OSError:
            continue
        for sub in subs:
            try:
                if sub.is_dir():
                    with os.scandir(sub.path):
                        pass  # readable: this user's bin
                    folders.append(sub.path)
            except OSError:
                continue  # another user's bin
    return folders


def list_items(roots: Optional[Iterable[str]] = None) -> list[dict]:
    items = []
    for folder in bin_folders(roots):
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if not e.name.startswith("$I"):
                continue
            payload = os.path.join(folder, "$R" + e.name[2:])
            if not os.path.lexists(payload):
                continue
            try:
                with open(e.path, "rb") as f:
                    info = parse_info(f.read(4096))
            except OSError:
                continue
            if not info:
                continue
            items.append({
                "id": e.path,
                "name": os.path.basename(info["original"].rstrip("\\/")) or info["original"],
                "original": info["original"],
                "folder": os.path.dirname(info["original"].rstrip("\\/")),
                "size_bytes": info["size"],
                "deleted_at": info["deleted_at"],
                "is_dir": os.path.isdir(payload),
            })
    items.sort(key=lambda i: -i["deleted_at"])
    return items


def _unique(path: str) -> str:
    if not os.path.lexists(path):
        return path
    folder, name = os.path.split(path)
    stem, ext = (name, "") if os.path.isdir(path) else os.path.splitext(name)
    n = 1
    while True:
        candidate = os.path.join(folder, f"{stem} ({n}){ext}")
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def restore(ids: Iterable[str], roots: Optional[Iterable[str]] = None) -> dict:
    """Put items back where they were deleted from. A name that is taken
    gets " (1)" added instead of replacing anything."""
    known = {i["id"]: i for i in list_items(roots)}
    restored, errors = [], []
    for item_id in ids:
        item = known.get(item_id)
        if not item:
            errors.append(f"{os.path.basename(item_id)}: not in the Recycle Bin any more")
            continue
        folder = item["folder"]
        reason = check_destination(folder) if folder else "unknown folder"
        if reason:
            errors.append(f"{item['name']}: {reason}; restore it from the Windows Recycle Bin")
            continue
        payload = os.path.join(os.path.dirname(item_id), "$R" + os.path.basename(item_id)[2:])
        try:
            os.makedirs(folder, exist_ok=True)
            target = _unique(item["original"])
            os.rename(payload, target)
            try:
                os.remove(item_id)
            except OSError:
                pass
            restored.append(target)
        except OSError as exc:
            errors.append(f"{item['name']}: {exc}")
    return {"restored": restored, "errors": errors}


def restore_paths(paths: Iterable[str], since: float, roots: Optional[Iterable[str]] = None) -> dict:
    """Undo for delete: restore the newest bin item for each original path."""
    wanted = {os.path.normcase(os.path.normpath(p)) for p in paths}
    chosen: dict[str, str] = {}
    for item in list_items(roots):  # newest first
        key = os.path.normcase(os.path.normpath(item["original"]))
        if key in wanted and key not in chosen and item["deleted_at"] >= since:
            chosen[key] = item["id"]
    missing = [p for p in paths if os.path.normcase(os.path.normpath(p)) not in chosen]
    result = restore(chosen.values(), roots) if chosen else {"restored": [], "errors": []}
    result["errors"] += [f"{os.path.basename(p)}: not found in the Recycle Bin" for p in missing]
    return result
