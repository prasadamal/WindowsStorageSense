"""
Junk cleaner: finds regenerable clutter (temp files, caches, crash dumps)
and removes it only after the user confirms.

Rules:
* Only the *contents* of a junk folder are removed, never the folder itself
  (deleting %TEMP% itself breaks running programs).
* Temp files touched in the last 24 hours are left alone; an installer may
  still be using them.
* Everything goes to the Recycle Bin through ``trash.trash_paths``. The one
  exception is the "Recycle Bin" category, whose whole purpose is to empty
  the bin; it is flagged ``permanent`` so the UI can say so.
* System locations (C:\\Windows\\...) need administrator rights. Without them
  those categories are reported but marked ``can_clean: false``.
"""

from __future__ import annotations

import fnmatch
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import work
from database import get_connection
from trash import path_size, trash_paths

IS_WINDOWS = sys.platform == "win32"
TEMP_MIN_AGE_SECONDS = 24 * 3600


@dataclass
class Target:
    """Entries of *directory* whose names match *pattern* are junk."""
    directory: str
    pattern: str = "*"


@dataclass
class Category:
    id: str
    label: str
    targets: list[Target]
    requires_admin: bool = False
    min_age_seconds: int = 0
    note: str = ""
    deletable: bool = True
    special: Optional[str] = None  # "recycle_bin"
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Environment helpers
# ---------------------------------------------------------------------------

def is_elevated() -> bool:
    """True if the backend runs with administrator rights."""
    if not IS_WINDOWS:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _paths() -> dict[str, str]:
    home = os.environ.get("USERPROFILE", str(Path.home()))
    sd = os.environ.get("SystemDrive", "C:")
    local = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
    return {
        "home": home,
        "windir": os.environ.get("SystemRoot", sd + "\\Windows"),
        "sd": sd,
        "local": local,
        "temp": os.environ.get("TEMP", os.path.join(local, "Temp")),
        "programdata": os.environ.get("ProgramData", sd + "\\ProgramData"),
    }


def _browser_profile_dirs(user_data: str) -> list[str]:
    """Chromium keeps one folder per profile: Default, Profile 1, Profile 2..."""
    if not os.path.isdir(user_data):
        return []
    out = []
    try:
        for entry in os.scandir(user_data):
            if entry.is_dir() and (entry.name == "Default" or entry.name.startswith("Profile ")):
                out.append(entry.path)
    except OSError:
        pass
    return out


def build_categories() -> list[Category]:
    p = _paths()
    j = os.path.join
    windir, local = p["windir"], p["local"]

    chrome_targets: list[Target] = []
    for prof in _browser_profile_dirs(j(local, "Google", "Chrome", "User Data")):
        chrome_targets += [Target(j(prof, "Cache")), Target(j(prof, "Code Cache"))]
    edge_targets: list[Target] = []
    for prof in _browser_profile_dirs(j(local, "Microsoft", "Edge", "User Data")):
        edge_targets += [Target(j(prof, "Cache")), Target(j(prof, "Code Cache"))]
    firefox_targets: list[Target] = []
    ff_root = j(local, "Mozilla", "Firefox", "Profiles")
    if os.path.isdir(ff_root):
        try:
            for entry in os.scandir(ff_root):
                if entry.is_dir():
                    firefox_targets.append(Target(j(entry.path, "cache2")))
        except OSError:
            pass

    browser_note = "Close the browser first; files it has open are skipped."

    return [
        Category("user_temp", "User Temp Folder", [Target(p["temp"])],
                 min_age_seconds=TEMP_MIN_AGE_SECONDS,
                 note="Files changed in the last 24 hours are kept."),
        Category("windows_temp", "Windows Temp Folder", [Target(j(windir, "Temp"))],
                 requires_admin=True, min_age_seconds=TEMP_MIN_AGE_SECONDS,
                 note="Files changed in the last 24 hours are kept."),
        Category("thumbnail_cache", "Thumbnail Cache",
                 [Target(j(local, "Microsoft", "Windows", "Explorer"), "thumbcache_*.db")],
                 note="Windows rebuilds thumbnails as you browse."),
        Category("windows_update_cache", "Windows Update Download Cache",
                 [Target(j(windir, "SoftwareDistribution", "Download"))],
                 requires_admin=True),
        Category("delivery_optimization", "Delivery Optimization Cache",
                 [Target(j(windir, "ServiceProfiles", "NetworkService", "AppData", "Local",
                           "Microsoft", "Windows", "DeliveryOptimization", "Cache"))],
                 requires_admin=True),
        Category("error_reports", "Windows Error Reports",
                 [Target(j(local, "Microsoft", "Windows", "WER", "ReportArchive")),
                  Target(j(local, "Microsoft", "Windows", "WER", "ReportQueue"))]),
        Category("crash_dumps", "Crash Dump Files",
                 [Target(j(local, "CrashDumps"))]),
        Category("system_crash_dumps", "System Crash Dumps",
                 [Target(j(windir, "Minidump")), Target(windir, "MEMORY.DMP")],
                 requires_admin=True),
        Category("chrome_cache", "Chrome Browser Cache", chrome_targets, note=browser_note),
        Category("edge_cache", "Microsoft Edge Browser Cache", edge_targets, note=browser_note),
        Category("firefox_cache", "Firefox Browser Cache", firefox_targets, note=browser_note),
        Category("npm_cache", "npm Cache (Developer)", [Target(j(local, "npm-cache"))]),
        Category("pip_cache", "pip Cache (Developer)", [Target(j(local, "pip", "Cache"))]),
        Category("nuget_cache", "NuGet Cache (Developer)", [Target(j(local, "NuGet", "Cache"))]),
        Category("recycle_bin", "Recycle Bin", [], special="recycle_bin",
                 note="Emptying the Recycle Bin deletes its contents permanently."),
        Category("windows_old", "Previous Windows installation (Windows.old)",
                 [Target(p["sd"] + os.sep, "Windows.old")], deletable=False,
                 note="Remove it from Windows Settings > System > Storage > Temporary files."),
    ]


# ---------------------------------------------------------------------------
# Enumeration
# ---------------------------------------------------------------------------

def _newest_mtime(path: str) -> float:
    try:
        newest = os.lstat(path).st_mtime
    except OSError:
        return time.time()
    if os.path.isdir(path) and not os.path.islink(path):
        for root, dirs, files in work.walk(path):
            for name in files + dirs:
                try:
                    newest = max(newest, os.lstat(os.path.join(root, name)).st_mtime)
                except OSError:
                    continue
    return newest


def _target_items(target: Target, min_age_seconds: int) -> list[str]:
    if not os.path.isdir(target.directory):
        return []
    items = []
    cutoff = time.time() - min_age_seconds
    try:
        with os.scandir(target.directory) as it:
            for entry in it:
                if not fnmatch.fnmatch(entry.name.lower(), target.pattern.lower()):
                    continue
                if min_age_seconds and _newest_mtime(entry.path) > cutoff:
                    continue
                items.append(entry.path)
    except OSError:
        pass
    return items


def _recycle_bin_info() -> tuple[int, int]:
    """(bytes, item_count) currently in the Recycle Bin. Windows only."""
    if not IS_WINDOWS:
        return 0, 0
    try:
        import ctypes
        from ctypes import wintypes

        class SHQUERYRBINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("i64Size", ctypes.c_longlong),
                        ("i64NumItems", ctypes.c_longlong)]

        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except Exception:
        pass
    return 0, 0


def _empty_recycle_bin() -> Optional[str]:
    """Empty the Recycle Bin on all drives. Returns an error string or None."""
    if not IS_WINDOWS:
        return "Emptying the Recycle Bin is only supported on Windows"
    try:
        import ctypes
        SHERB_NOCONFIRMATION, SHERB_NOPROGRESSUI, SHERB_NOSOUND = 0x1, 0x2, 0x4
        hr = ctypes.windll.shell32.SHEmptyRecycleBinW(
            None, None, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        )
        # S_OK, or E_UNEXPECTED when the bin was already empty
        if hr in (0, -2147418113):
            return None
        return f"SHEmptyRecycleBin failed (HRESULT {hr & 0xFFFFFFFF:#010x})"
    except Exception as exc:
        return str(exc)


def _describe(cat: Category, elevated: bool) -> dict:
    if cat.special == "recycle_bin":
        size, count = _recycle_bin_info()
        items: list[str] = []
    else:
        items = []
        for t in cat.targets:
            items += _target_items(t, cat.min_age_seconds)
        size = sum(path_size(i) for i in items)
        count = len(items)

    paths = [t.directory if t.pattern == "*" else os.path.join(t.directory, t.pattern)
             for t in cat.targets
             if os.path.isdir(t.directory)]
    can_clean = cat.deletable and (elevated or not cat.requires_admin) and count > 0
    return {
        "id": cat.id,
        "label": cat.label,
        "paths": paths,
        "items": items,
        "item_count": count,
        "size_bytes": size,
        "exists": count > 0,
        "requires_admin": cat.requires_admin,
        "deletable": cat.deletable,
        "can_clean": can_clean,
        "permanent": cat.special == "recycle_bin",
        "note": cat.note,
    }


def list_junk() -> list[dict]:
    """All junk categories with what is cleanable in each (no DB writes)."""
    elevated = is_elevated()
    return [_describe(c, elevated) for c in build_categories()]


def scan_junk(session_id: Optional[int] = None) -> list[dict]:
    """Scan all junk categories, persist the totals for *session_id*, return them."""
    categories = list_junk()
    if session_id:
        conn = get_connection()
        try:
            conn.execute("DELETE FROM junk_items WHERE session_id=?", (session_id,))
            for cat in categories:
                for p in cat["paths"]:
                    conn.execute(
                        "INSERT INTO junk_items(session_id, category, path, size_bytes) VALUES(?,?,?,?)",
                        (session_id, cat["id"], p, cat["size_bytes"]),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
        finally:
            conn.close()
    # The per-item list is only needed internally.
    return [{k: v for k, v in c.items() if k != "items"} for c in categories]


def delete_junk_categories(category_ids: list[str], dry_run: bool = False) -> dict:
    """Clean the selected categories. Items go to the Recycle Bin."""
    elevated = is_elevated()
    wanted = set(category_ids)
    cats = [c for c in build_categories() if c.id in wanted]

    moved_bytes = 0
    freed_bytes = 0
    errors: list[str] = []
    skipped: list[str] = []
    breakdown: list[dict] = []

    for cat in cats:
        if work.stopping():
            skipped.append(f"{cat.label}: stopped before this one")
            continue
        info = _describe(cat, elevated)
        if not cat.deletable:
            skipped.append(f"{cat.label}: {cat.note}")
            continue
        if cat.requires_admin and not elevated:
            skipped.append(f"{cat.label}: needs administrator rights")
            continue

        if cat.special == "recycle_bin":
            if info["size_bytes"] == 0:
                continue
            err = None if dry_run else _empty_recycle_bin()
            if err:
                errors.append(f"{cat.label}: {err}")
            else:
                freed_bytes += info["size_bytes"]
                breakdown.append({"id": cat.id, "bytes": info["size_bytes"],
                                  "count": info["item_count"], "permanent": True})
            continue

        allow = [t.directory for t in cat.targets]
        result = trash_paths(info["items"], dry_run=dry_run, allow_inside=allow)
        moved_bytes += result["bytes"]
        errors += result["errors"]
        skipped += result["skipped"]
        breakdown.append({"id": cat.id, "bytes": result["bytes"],
                          "count": result["count"], "permanent": False})

    return {
        "dry_run": dry_run,
        # total handled: recycled + permanently freed (kept for older UIs)
        "deleted_bytes": moved_bytes + freed_bytes,
        "moved_to_recycle_bin_bytes": moved_bytes,
        "permanently_freed_bytes": freed_bytes,
        "categories_processed": len(breakdown),
        "categories": breakdown,
        "skipped": skipped,
        "errors": errors[:50],
        "error_count": len(errors),
    }
