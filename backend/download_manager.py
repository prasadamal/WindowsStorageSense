"""
Download Manager & Organizer.

Shows all contents of the Downloads folder grouped by type,
flags old files, and can auto-organize into subfolders.
"""

import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from trash import trash_paths


_DEFAULT_DOWNLOADS = Path.home() / "Downloads"
DOWNLOADS_PATH = _DEFAULT_DOWNLOADS


def downloads_dir_() -> str:
    """Where Windows really keeps Downloads (it may have been moved to another
    drive, e.g. by Organise my PC), falling back to the usual place."""
    if DOWNLOADS_PATH is not _DEFAULT_DOWNLOADS:      # set explicitly (tests)
        return str(DOWNLOADS_PATH)
    try:
        from organiser import known_folders
        p = known_folders.current("Downloads")
        if p and os.path.isdir(p):
            return p
    except Exception:
        pass
    try:
        from content_search.rules import _shell_folders
        p = _shell_folders().get("Downloads")
        if p and os.path.isdir(p):
            return p
    except Exception:
        pass
    return str(_DEFAULT_DOWNLOADS)

ORGANIZER_MAP: dict[str, str] = {
    # Images
    ".jpg": "Images", ".jpeg": "Images", ".png": "Images", ".gif": "Images",
    ".bmp": "Images", ".heic": "Images", ".webp": "Images", ".svg": "Images",
    # Documents
    ".pdf": "Documents", ".doc": "Documents", ".docx": "Documents",
    ".xls": "Documents", ".xlsx": "Documents", ".ppt": "Documents",
    ".pptx": "Documents", ".txt": "Documents", ".csv": "Documents",
    ".odt": "Documents", ".rtf": "Documents",
    # Videos
    ".mp4": "Videos", ".mkv": "Videos", ".avi": "Videos", ".mov": "Videos",
    ".wmv": "Videos", ".flv": "Videos", ".m4v": "Videos",
    # Music
    ".mp3": "Music", ".flac": "Music", ".aac": "Music", ".wav": "Music",
    ".ogg": "Music", ".m4a": "Music",
    # Installers
    ".exe": "Installers", ".msi": "Installers", ".dmg": "Installers",
    ".pkg": "Installers",
    # Archives
    ".zip": "Archives", ".rar": "Archives", ".7z": "Archives",
    ".tar": "Archives", ".gz": "Archives", ".bz2": "Archives",
    ".iso": "Archives",
}


def list_downloads(stale_days: int = 90) -> dict:
    downloads_dir = downloads_dir_()
    if not os.path.isdir(downloads_dir):
        return {"path": downloads_dir, "exists": False, "files": [], "total_bytes": 0}

    now_ts = datetime.now(timezone.utc).timestamp()
    cutoff_ts = now_ts - stale_days * 86400

    files = []
    total_bytes = 0

    try:
        for entry in os.scandir(downloads_dir):
            if not entry.is_file(follow_symlinks=False):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
                size = st.st_size
                atime = st.st_atime
                mtime = st.st_mtime
                ext = Path(entry.name).suffix.lower()
                category = ORGANIZER_MAP.get(ext, "Other")
                is_stale = atime < cutoff_ts and mtime < cutoff_ts

                files.append({
                    "name": entry.name,
                    "path": entry.path,
                    "size_bytes": size,
                    "category": category,
                    "extension": ext,
                    "last_accessed": datetime.fromtimestamp(atime, tz=timezone.utc).isoformat(),
                    "last_modified": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(),
                    "is_stale": is_stale,
                })
                total_bytes += size
            except OSError:
                continue
    except (PermissionError, OSError):
        pass

    # Group by category
    grouped: dict[str, list] = {}
    for f in files:
        grouped.setdefault(f["category"], []).append(f)

    return {
        "path": downloads_dir,
        "exists": True,
        "files": sorted(files, key=lambda x: x["size_bytes"], reverse=True),
        "grouped": {cat: sorted(grp, key=lambda x: x["size_bytes"], reverse=True)
                    for cat, grp in grouped.items()},
        "total_bytes": total_bytes,
        "stale_count": sum(1 for f in files if f["is_stale"]),
        "stale_bytes": sum(f["size_bytes"] for f in files if f["is_stale"]),
    }


# Downloads still arriving (browsers, torrent apps) and files from the last hour
# are never moved: the program writing them would lose them.
PARTIAL_EXTS = frozenset(".crdownload .part .partial .download .opdownload .tmp .!ut .!qb .aria2 .bc! .dlpart".split())
RECENT_SECONDS = 3600


def plan_organize(now: float | None = None) -> dict:
    """Which files in Downloads would move into type folders (Images,
    Documents...), and which stay and why. Nothing is moved here."""
    import time as _time

    import safety
    from organiser.classify import never_touch
    from content_search.rules import is_secret_file

    now = now or _time.time()
    root = downloads_dir_()
    if not os.path.isdir(root):
        return {"success": False, "error": "Downloads folder not found", "ops": [], "skipped": []}
    ops, skipped, taken = [], [], set()
    try:
        entries = list(os.scandir(root))
    except OSError as e:
        return {"success": False, "error": str(e), "ops": [], "skipped": []}
    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        name = entry.name
        ext = Path(name).suffix.lower()
        attrs = getattr(st, "st_file_attributes", 0)
        reason = None
        if ext in PARTIAL_EXTS:
            reason = "still downloading"
        elif now - st.st_mtime < RECENT_SECONDS:
            reason = "downloaded in the last hour"
        elif attrs & 0x6 or name.startswith("."):
            reason = "hidden or system file"
        elif never_touch(name) or is_secret_file(name):
            reason = "settings, shortcut or secret file"
        else:
            reason = safety.check_modifiable(entry.path)
        if reason:
            skipped.append({"name": name, "reason": reason})
            continue
        category = ORGANIZER_MAP.get(ext, "Other")
        dest_dir = os.path.join(root, category)
        stem, suffix = os.path.splitext(name)
        target = os.path.join(dest_dir, name)
        n = 1
        while os.path.exists(target) or target in taken:
            target = os.path.join(dest_dir, f"{stem} ({n}){suffix}")
            n += 1
        taken.add(target)
        ops.append({"action": "move", "src": entry.path, "dst": target, "size": st.st_size, "mtime": st.st_mtime,
                    "unit": False, "source_root": root, "name": name})
    return {"success": True, "ops": ops, "skipped": skipped}


def organize_downloads(dry_run: bool = True, wait: bool = False) -> dict:
    """Preview (dry_run) or start sorting Downloads into type folders. Runs
    through Organise my PC's engine: journal, progress, and Undo."""
    plan = plan_organize()
    if not plan["success"]:
        return plan
    ops = plan["ops"]
    result = {"success": True, "dry_run": dry_run, "files_moved": len(ops),
              "operations": [{"from": o["src"], "to": o["dst"]} for o in ops[:500]],
              "skipped": plan["skipped"][:200], "skipped_count": len(plan["skipped"]), "errors": []}
    if dry_run or not ops:
        return result
    from organiser import api as organiser_api
    runner = organiser_api.runner()
    run_id = runner.start(ops, {"kind": "downloads", "items": len(ops)}, remove_empty=False)
    if wait:
        runner.wait(60)
    result["run_id"] = run_id
    return result


def delete_stale_downloads(stale_days: int = 90, dry_run: bool = False) -> dict:
    """Send stale download files to the Recycle Bin. Never permanent delete."""
    if stale_days < 1:
        return {"error": "stale_days must be at least 1"}
    info = list_downloads(stale_days=stale_days)
    stale = [f["path"] for f in info["files"] if f["is_stale"]]
    result = trash_paths(stale, dry_run=dry_run)
    return {
        "dry_run": dry_run,
        "deleted_count": result["count"],
        "paths": result["paths"],
        "bytes_freed": result["bytes"],
        "skipped": result["skipped"],
        "errors": result["errors"],
    }
