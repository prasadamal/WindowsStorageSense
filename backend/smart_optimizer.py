"""
Smart Optimizer — AI-driven filesystem intelligence.

Features:
 1. Empty folder detection & bulk removal
 2. Similar/duplicate folder detection & merge
 3. C: drive space-recovery advisor (find large moveable data)
 4. SSD vs HDD placement intelligence
 5. Scattered media file consolidation finder
"""

import os
import pathlib
import platform
import subprocess
from collections import defaultdict
from difflib import SequenceMatcher
from typing import Optional

import psutil

from safety import (
    check_destination,
    check_modifiable,
    is_blocked_path,
    is_protected_tree,
    normalize,
    skip_in_user_scan,
    user_scan_root_problem,
)
from trash import trash_paths
from file_explorer import safe_move
import drives
import work


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _dir_size(p: pathlib.Path) -> int:
    """Recursively sum file sizes under a directory."""
    total = 0
    try:
        for entry in work.everything_under(p):
            st = work.regular_file(entry)
            total += st.st_size if st else 0
    except (PermissionError, OSError):
        pass
    return total


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


# Folders that hold structure programs expect to exist even when empty (a git
# repository breaks if its empty refs/ folders disappear) are never descended
# into or offered: see safety.skip_in_user_scan().
def _collect_empty(path: str, found: list[str]) -> bool:
    """Return True if *path* holds no files at any depth; record empty dirs."""
    work.check(path)
    try:
        entries = list(os.scandir(path))
    except OSError:
        return False  # unreadable: treat as not empty
    empty = True
    for entry in entries:
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            empty = False
            continue
        if not is_dir:
            empty = False  # a file, or a link
        elif skip_in_user_scan(entry):
            empty = False
        elif not _collect_empty(entry.path, found):
            empty = False
    if empty:
        found.append(path)
    return empty


def _has_no_files(path: str) -> bool:
    """True if *path* is a folder with no files (or links) at any depth."""
    if not os.path.isdir(path):
        return False
    walk_errors: list[OSError] = []
    for root, dirs, files in os.walk(path, followlinks=False, onerror=walk_errors.append):
        if files or any(os.path.islink(os.path.join(root, d)) for d in dirs):
            return False
    return not walk_errors  # an unreadable sub-folder might hold files


# ---------------------------------------------------------------------------
# 1. Empty folder detection
# ---------------------------------------------------------------------------

def scan_empty_folders(root_paths: list[str]) -> list[dict]:
    """Return the top-most folders under *root_paths* that contain no files.

    Nested empty folders are covered by their empty parent, so only the
    parent is listed. The roots themselves are never listed.
    """
    found: list[str] = []
    for root in root_paths:
        if not os.path.isdir(root) or user_scan_root_problem(root):
            continue
        sub: list[str] = []
        _collect_empty(root, sub)
        found += [p for p in sub if normalize(p) != normalize(root)]

    found_norm = {normalize(p) for p in found}
    results: list[dict] = []
    for p in found:
        parent_norm = normalize(os.path.dirname(p))
        if parent_norm in found_norm:
            continue  # its parent is listed already
        if check_modifiable(p) is not None:
            continue
        results.append({"path": p, "name": os.path.basename(p), "parent": os.path.dirname(p)})
    return results


def delete_empty_folders(paths: list[str], dry_run: bool = False) -> dict:
    """Send empty folders to the Recycle Bin, re-checking that they are still empty."""
    result = trash_paths(
        paths,
        dry_run=dry_run,
        check=lambda p: None if _has_no_files(p) else "folder is no longer empty",
    )
    return {
        "dry_run": dry_run,
        "deleted": result["count"],
        "paths": result["paths"],
        "skipped": result["skipped"],
        "errors": result["skipped"] + result["errors"],
    }


# ---------------------------------------------------------------------------
# 2. Similar / duplicate folder detection
# ---------------------------------------------------------------------------

# Common synonyms that users scatter across drives
_SYNONYM_GROUPS: list[frozenset[str]] = [
    frozenset(["movie", "movies", "film", "films", "cinema", "video", "videos"]),
    frozenset(["music", "song", "songs", "audio", "mp3", "tracks", "track"]),
    frozenset(["picture", "pictures", "photo", "photos", "image", "images", "gallery"]),
    frozenset(["document", "documents", "docs", "doc", "work", "files"]),
    frozenset(["download", "downloads"]),
    frozenset(["backup", "backups", "bak", "archive", "archives"]),
    frozenset(["game", "games", "gaming"]),
    frozenset(["book", "books", "ebook", "ebooks", "reading"]),
]


def _synonym_key(name: str) -> Optional[str]:
    n_full = name.lower().strip()
    for group in _SYNONYM_GROUPS:
        if n_full in group:
            return "|".join(sorted(group))
    return None


def _name_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def find_similar_folders(root_paths: list[str]) -> list[dict]:
    """
    Find groups of folders that likely contain the same kind of content,
    e.g. 'Movies' and 'Films' on separate drives.
    """
    # Collect all immediate subdirectories from each root
    all_dirs: list[pathlib.Path] = []
    for root_str in root_paths:
        root = pathlib.Path(root_str)
        if not root.exists():
            continue
        try:
            for child in root.iterdir():
                if child.is_dir() and not is_blocked_path(str(child)):
                    all_dirs.append(child)
        except (PermissionError, OSError):
            pass

    # Group by synonym key
    by_key: dict[str, list[pathlib.Path]] = defaultdict(list)
    for d in all_dirs:
        key = _synonym_key(d.name)
        if key:
            by_key[key].append(d)

    # Also cluster by string similarity (≥ 0.82) for names not in synonym list
    unkeyed = [d for d in all_dirs if not _synonym_key(d.name)]
    sim_groups: list[list[pathlib.Path]] = []
    used: set[int] = set()
    for i, da in enumerate(unkeyed):
        if i in used:
            continue
        group = [da]
        used.add(i)
        for j, db in enumerate(unkeyed):
            if j in used or j <= i:
                continue
            if _name_similarity(da.name, db.name) >= 0.82:
                group.append(db)
                used.add(j)
        if len(group) > 1:
            sim_groups.append(group)

    groups: list[dict] = []

    for key, dirs in by_key.items():
        if len(dirs) > 1:
            groups.append({
                "reason": "synonym_names",
                "label": "Similar name group",
                "folders": [
                    {"path": str(d), "name": d.name, "size_bytes": _dir_size(d)}
                    for d in dirs
                ],
            })

    for grp in sim_groups:
        groups.append({
            "reason": "similar_name",
            "label": "Similar folder names",
            "folders": [
                {"path": str(d), "name": d.name, "size_bytes": _dir_size(d)}
                for d in grp
            ],
        })

    return groups


def merge_folders(source: str, destination: str, dry_run: bool = True) -> dict:
    """
    Move every file from *source* into *destination*, keeping sub-folder
    structure and renaming on collisions. Afterwards only folders left
    *empty* are removed; anything that could not be moved stays put.
    """
    src = pathlib.Path(source)
    dst = pathlib.Path(destination)

    if not src.is_dir():
        return {"error": f"Source folder not found: {source}"}
    reason = check_modifiable(source) or check_destination(destination)
    if reason:
        return {"error": f"Merge refused: {reason}"}
    s_norm, d_norm = normalize(source), normalize(destination)
    if s_norm == d_norm or d_norm.startswith(s_norm + "\\") or s_norm.startswith(d_norm + "\\"):
        return {"error": "Merge refused: one folder is inside the other"}

    ops: list[dict] = []
    errors: list[str] = []
    planned: set[str] = set()

    stopped = False
    for root, _dirs, files in work.walk(src, followlinks=False):
        for name in [] if stopped else files:
            if not dry_run and work.stopping():
                errors.append("Stopped: the files not moved yet are still in the old folder")
                stopped = True
                break
            item = pathlib.Path(root) / name
            if item.is_symlink():
                continue
            target = dst / item.relative_to(src)
            stem, suffix = target.stem, target.suffix
            n = 1
            while target.exists() or str(target) in planned:
                target = target.parent / f"{stem} ({n}){suffix}"
                n += 1
            planned.add(str(target))
            op = {"from": str(item), "to": str(target)}
            if dry_run:
                ops.append(op)
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                safe_move(str(item), str(target))
                ops.append(op)
                work.item_done()
            except work.Cancelled:
                continue            # the next look at stopping() ends it
            except Exception as exc:
                errors.append(f"{item}: {exc}")

    left_behind = 0
    if not dry_run:
        # Remove folders that are now empty, deepest first. Never rmtree.
        for root, dirs, files in os.walk(src, topdown=False, followlinks=False):
            if files or any(os.path.islink(os.path.join(root, d)) for d in dirs):
                left_behind += len(files)
                continue
            try:
                os.rmdir(root)
            except OSError:
                pass

    return {
        "moved": len(ops),
        "operations": ops if dry_run else [],
        "errors": errors,
        "left_behind": left_behind,
        "dry_run": dry_run,
    }


# ---------------------------------------------------------------------------
# 3. C: drive space-recovery advisor
# ---------------------------------------------------------------------------

_SYSTEM_DIR_NAMES: set[str] = {
    "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information", "recovery", "boot",
    "perflogs", "msocache",
}

_MOVEABLE_HOME_DIRS = [
    "Documents", "Downloads", "Videos", "Music", "Pictures",
    "Desktop", "OneDrive", "3D Objects", "Saved Games",
]


def get_c_drive_hogs(min_size_mb: int = 100, top_n: int = 25) -> list[dict]:
    """
    Find large non-system directories on C: drive that are candidates
    for moving to another drive to free up system-drive space.
    """
    min_bytes = min_size_mb * 1_048_576
    home = pathlib.Path.home()
    candidates: list[pathlib.Path] = []

    # 1. Standard user data directories
    for name in _MOVEABLE_HOME_DIRS:
        p = home / name
        if p.exists():
            candidates.append(p)

    # 2. Top-level folders on system drive that aren't system
    system_drive = os.environ.get("SystemDrive", "C:")
    c_drive = pathlib.Path(system_drive + os.sep)
    if c_drive.exists():
        try:
            for child in c_drive.iterdir():
                if child.is_dir() and child.name.lower() not in _SYSTEM_DIR_NAMES:
                    candidates.append(child)
        except (PermissionError, OSError):
            pass

    seen: set[str] = set()
    results: list[dict] = []

    for path in candidates:
        if str(path) in seen:
            continue
        seen.add(str(path))
        size = _dir_size(path)
        if size >= min_bytes:
            results.append({
                "path": str(path),
                "name": path.name,
                "parent": str(path.parent),
                "size_bytes": size,
                "size_human": _human(size),
                "moveable": True,
            })

    results.sort(key=lambda x: x["size_bytes"], reverse=True)
    return results[:top_n]


# ---------------------------------------------------------------------------
# 4. SSD vs HDD placement intelligence
# ---------------------------------------------------------------------------

def _detect_drive_type(mountpoint: str) -> str:
    """Best-effort: return 'SSD', 'HDD', or 'Unknown'."""
    if platform.system() != "Windows":
        return "Unknown"
    try:
        drive_letter = pathlib.Path(mountpoint).drive  # e.g. 'C:'
        if not drive_letter:
            return "Unknown"
        # Validate: must be a single ASCII letter strictly in A–Z range to prevent injection.
        letter_char = drive_letter[0].upper()
        if not ('A' <= letter_char <= 'Z'):
            return "Unknown"
        # Pass the drive letter as a separate PowerShell variable to
        # avoid any f-string injection into the command string.
        ps = (
            "$letter = $env:_DRIVE_LETTER; "
            "$disk = Get-Partition -DriveLetter $letter "
            "-ErrorAction SilentlyContinue | Get-Disk -ErrorAction SilentlyContinue; "
            "if ($disk) { $disk.MediaType } else { 'Unknown' }"
        )
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=5,
            env={**__import__("os").environ, "_DRIVE_LETTER": letter_char},
        )
        output = result.stdout.strip()
        if "SSD" in output:
            return "SSD"
        if "HDD" in output or "Unspecified" in output or "Fixed" in output:
            return "HDD"
    except Exception:
        pass
    return "Unknown"


def get_drive_placement_advice() -> dict:
    """
    Inspect all drives, classify SSD vs HDD, and produce recommendations:
    - Move large media files from SSD → HDD
    - Consider pinning frequently-used data to SSD
    """
    found: list[dict] = []
    for part in psutil.disk_partitions(all=False):
        work.check()
        if not drives.answers(drives.volume_of(part.mountpoint)):
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
            found.append({
                "path": part.mountpoint,
                "device": part.device,
                "fstype": part.fstype,
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "percent_used": round(usage.percent, 1),
                "drive_type": _detect_drive_type(part.mountpoint),
            })
        except OSError:
            pass

    ssds = [d for d in found if d["drive_type"] == "SSD"]
    hdds = [d for d in found if d["drive_type"] == "HDD"]
    recommendations: list[dict] = []

    _LARGE_MEDIA_EXTS = {
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
        ".m4v", ".iso", ".img",
    }

    if ssds and hdds:
        large_on_ssd: list[dict] = []
        for ssd in ssds:
            try:
                for entry in work.everything_under(ssd["path"]):
                    if not entry.is_file():
                        continue
                    if entry.suffix.lower() not in _LARGE_MEDIA_EXTS:
                        continue
                    if is_protected_tree(str(entry), resolve=False):
                        continue
                    try:
                        sz = entry.stat().st_size
                        if sz > 524_288_000:  # > 500 MB
                            large_on_ssd.append({
                                "path": str(entry),
                                "name": entry.name,
                                "size_bytes": sz,
                                "from_drive": ssd["path"],
                                "suggested_drive": hdds[0]["path"],
                            })
                    except OSError:
                        pass
                    if len(large_on_ssd) >= 30:
                        break
            except (PermissionError, OSError):
                pass

        if large_on_ssd:
            total_bytes = sum(f["size_bytes"] for f in large_on_ssd)
            recommendations.append({
                "type": "move_media_to_hdd",
                "title": "Move large media files from SSD to HDD",
                "description": (
                    f"{len(large_on_ssd)} large video/image files "
                    f"({_human(total_bytes)}) occupy your SSD. "
                    "Moving them to HDD frees SSD space and may improve system performance."
                ),
                "files": large_on_ssd,
                "potential_savings": total_bytes,
            })
        else:
            recommendations.append({
                "type": "ok",
                "title": "SSD looks optimally used",
                "description": "No large media files detected on your SSD. Good placement!",
                "files": [],
                "potential_savings": 0,
            })
    elif ssds:
        recommendations.append({
            "type": "info",
            "title": "SSD only — consider adding an HDD",
            "description": "All your drives are SSDs. Consider adding a large HDD for media storage.",
            "files": [],
            "potential_savings": 0,
        })
    else:
        recommendations.append({
            "type": "info",
            "title": "Drive type detection not available",
            "description": (
                "Could not determine SSD vs HDD type. "
                "Run on Windows with PowerShell for full drive analysis."
            ),
            "files": [],
            "potential_savings": 0,
        })

    return {"drives": found, "recommendations": recommendations}


# ---------------------------------------------------------------------------
# 5. Scattered file finder
# ---------------------------------------------------------------------------

_SCATTER_MEDIA_EXTS = {
    ".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a",   # music
    ".mp4", ".mkv", ".avi", ".mov", ".wmv",              # video
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp",    # images
}

_LIBRARY_PATHS = {
    "Music":    pathlib.Path.home() / "Music",
    "Videos":   pathlib.Path.home() / "Videos",
    "Pictures": pathlib.Path.home() / "Pictures",
}


def find_scattered_files(root_paths: list[str], limit: int = 200) -> list[dict]:
    """
    Find media files that live outside the standard library folders,
    i.e. scattered across random directories.
    """
    lib_strs = {str(p).lower() for p in _LIBRARY_PATHS.values()}
    results: list[dict] = []

    for root_str in root_paths:
        root = pathlib.Path(root_str)
        if not root.exists():
            continue
        try:
            for entry in work.everything_under(root):
                if not entry.is_file():
                    continue
                if entry.suffix.lower() not in _SCATTER_MEDIA_EXTS:
                    continue
                if is_protected_tree(str(entry), resolve=False):
                    continue
                # Skip if already inside a library dir
                entry_lower = str(entry).lower()
                if any(entry_lower.startswith(lib) for lib in lib_strs):
                    continue
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0

                # Determine where it should go
                ext = entry.suffix.lower()
                if ext in {".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a"}:
                    suggested = str(_LIBRARY_PATHS["Music"])
                elif ext in {".mp4", ".mkv", ".avi", ".mov", ".wmv"}:
                    suggested = str(_LIBRARY_PATHS["Videos"])
                else:
                    suggested = str(_LIBRARY_PATHS["Pictures"])

                results.append({
                    "path": str(entry),
                    "name": entry.name,
                    "size_bytes": size,
                    "extension": ext,
                    "suggested_destination": suggested,
                })
                if len(results) >= limit:
                    break
        except (PermissionError, OSError):
            pass
        if len(results) >= limit:
            break

    return sorted(results, key=lambda x: x["size_bytes"], reverse=True)
