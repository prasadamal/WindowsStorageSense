"""
The single place where the app removes anything from disk.

Every delete path in the backend calls ``trash_paths()``. It:

* runs every path through ``safety.check_modifiable()``;
* supports ``dry_run``: it reports exactly what would be removed and touches
  nothing;
* sends items to the Recycle Bin (send2trash). It never deletes permanently;
* refuses items that Windows could not put in the Recycle Bin. send2trash
  passes FOF_NOCONFIRMATION, so Windows would otherwise *permanently*
  delete, without asking, anything on a drive without a Recycle Bin
  (removable / network drives) or anything too large for the bin.
"""

from __future__ import annotations

import os
import sys
from typing import Callable, Iterable, Optional

import work
from safety import check_modifiable

IS_WINDOWS = sys.platform == "win32"

# Windows' default Recycle Bin capacity is roughly 5 % of the volume. Anything
# bigger than that would be destroyed instead of recycled.
RECYCLE_BIN_MAX_FRACTION = 0.05

try:
    import send2trash as _send2trash_mod
    HAS_SEND2TRASH = True
except ImportError:  # pragma: no cover
    _send2trash_mod = None
    HAS_SEND2TRASH = False


def _send_to_trash(path: str) -> None:
    """Indirection point so tests can substitute a fake Recycle Bin."""
    if not HAS_SEND2TRASH:
        raise RuntimeError("send2trash is not installed")
    _send2trash_mod.send2trash(path)


def path_size(path: str) -> int:
    """Size of a file, or the total size of a directory tree (symlinks not followed)."""
    try:
        if os.path.islink(path) or not os.path.isdir(path):
            return os.lstat(path).st_size
    except OSError:
        return 0
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        work.check()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _volume_info(path: str) -> tuple[Optional[int], Optional[int]]:
    """Return (drive_type, total_bytes) for the volume holding *path* (Windows only)."""
    if not IS_WINDOWS:
        return None, None
    try:
        import ctypes
        import shutil

        drive = os.path.splitdrive(os.path.abspath(path))[0]
        if not drive:
            return None, None
        root = drive + "\\"
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))
        total = shutil.disk_usage(root).total
        return drive_type, total
    except Exception:
        return None, None


_DRIVE_FIXED = 3


def recycle_bin_problem(path: str, size: int) -> Optional[str]:
    """Return a reason if Windows would permanently delete *path* instead of recycling it."""
    drive_type, total = _volume_info(path)
    if drive_type is not None and drive_type != _DRIVE_FIXED:
        return "this drive has no Recycle Bin, so Windows would delete it permanently; remove it yourself if you are sure"
    if total and size > total * RECYCLE_BIN_MAX_FRACTION:
        return "too large for the Recycle Bin, so Windows would delete it permanently; remove it yourself if you are sure"
    return None


def trash_paths(
    paths: Iterable[str],
    *,
    dry_run: bool = False,
    allow_inside: Iterable[str] = (),
    check: Optional[Callable[[str], Optional[str]]] = None,
) -> dict:
    """Send *paths* to the Recycle Bin after safety checks.

    ``check`` is an optional extra per-path rule; return a reason to skip.

    Returns::

        {
          "dry_run": bool,
          "paths":   [...],   # removed (or, in a dry run, that would be)
          "count":   int,
          "bytes":   int,
          "skipped": ["<path>: <reason>", ...],
          "errors":  ["<path>: <error>", ...],
        }
    """
    allow_inside = list(allow_inside)
    done: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    total_bytes = 0
    seen: set[str] = set()
    paths = list(paths)
    if not dry_run:
        work.expect(len(paths))

    for i, path in enumerate(paths):
        if not dry_run and work.stopping():
            skipped.append(work.left_message(len(paths) - i))
            break
        if not path or path in seen:
            continue
        seen.add(path)

        reason = check_modifiable(path, allow_inside=allow_inside)
        if reason is None and check is not None:
            reason = check(path)
        if reason:
            skipped.append(f"{path}: {reason}")
            continue
        if not os.path.lexists(path):
            skipped.append(f"{path}: no longer exists")
            continue

        size = path_size(path)
        reason = recycle_bin_problem(path, size)
        if reason:
            skipped.append(f"{path}: {reason}")
            continue

        if dry_run:
            done.append(path)
            total_bytes += size
            continue
        try:
            _send_to_trash(path)
        except Exception as exc:  # in use, access denied, ...
            errors.append(f"{path}: {exc}")
            continue
        done.append(path)
        total_bytes += size
        work.item_done()

    return {
        "dry_run": dry_run,
        "paths": done,
        "count": len(done),
        "bytes": total_bytes,
        "skipped": skipped,
        "errors": errors,
    }
