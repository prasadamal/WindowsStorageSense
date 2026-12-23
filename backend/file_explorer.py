"""
File Explorer module — browse and manage the filesystem.

Provides directory listing, file operations (create, rename, move, copy,
delete, open), quick-access locations, and clipboard-style cut/copy/paste.
"""

import os
import shutil
import stat
import pathlib
import subprocess
from datetime import datetime

from safety import check_destination, check_modifiable, normalize, validate_file_name
from trash import trash_paths
from private_area import is_private
import drives
import work


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Windows file attribute bits (os.stat_result.st_file_attributes)
ATTR_READONLY = 0x1
ATTR_HIDDEN = 0x2
ATTR_SYSTEM = 0x4
ATTR_OFFLINE = 0x1000
ATTR_PINNED = 0x80000
ATTR_UNPINNED = 0x100000
ATTR_RECALL_ON_OPEN = 0x40000
ATTR_RECALL_ON_DATA_ACCESS = 0x400000


def cloud_state(attrs: int) -> str | None:
    """'online' for OneDrive/cloud files that are not on this PC, 'pinned' for
    "always keep on this device". None for ordinary files."""
    if attrs & (ATTR_RECALL_ON_DATA_ACCESS | ATTR_RECALL_ON_OPEN | ATTR_OFFLINE):
        return "online"
    if attrs & ATTR_PINNED:
        return "pinned"
    return None


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).isoformat()


def _entry_dict(name: str, full: str, is_dir: bool, st, is_link: bool = False) -> dict:
    # Runs once per item, so 100,000 times for a very big folder: keep it lean.
    if st is None:
        attrs, size, modified, created = 0, 0, "", ""
    else:
        attrs = getattr(st, "st_file_attributes", 0)
        size = 0 if is_dir else st.st_size
        modified = _iso(st.st_mtime)
        born = getattr(st, "st_birthtime", st.st_ctime)
        created = modified if born == st.st_mtime else _iso(born)
    ext = "" if is_dir else os.path.splitext(name)[1].lower()
    return {
        "name": name,
        "path": full,
        "is_dir": is_dir,
        "size_bytes": size,
        "modified": modified,
        "created": created,
        "extension": ext,
        "icon": _icon_for(is_dir, ext),
        "hidden": bool(attrs & ATTR_HIDDEN) or name.startswith("."),
        "system": bool(attrs & ATTR_SYSTEM),
        "readonly": bool(attrs & ATTR_READONLY),
        "cloud": cloud_state(attrs),
        "link": is_link,
    }


def _link_details(path: str, nth: int) -> tuple[bool, os.stat_result | None]:
    """(is a folder, details) of what a link points to, or of the link itself when
    the drive it points to does not answer."""
    try:
        target = os.readlink(path)
        volume = drives.volume_of(target) if os.path.isabs(target) else ""
        if volume and volume != drives.volume_of(path) and not drives.answers(volume, 1.0):
            st = os.lstat(path)
            return bool(getattr(st, "st_file_attributes", 0) & 0x10), st      # a link to a folder
    except (OSError, ValueError):
        pass
    st = os.stat(path)
    return stat.S_ISDIR(st.st_mode), st


def _format_entry(path: pathlib.Path) -> dict:
    """Return a normalised dict describing a single filesystem entry."""
    try:
        st = path.stat()
    except (PermissionError, OSError):
        st = None
    try:
        is_dir = path.is_dir()
    except OSError:
        is_dir = False
    return _entry_dict(path.name or str(path), str(path), is_dir, st, path.is_symlink())


# Where an extension is in two groups, the later one here wins (".ts" is video).
_ICON_BY_EXT = {
    ext: icon
    for icon, exts in (
        ("code", (".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".xml", ".yaml", ".yml", ".sh", ".bat")),
        ("archive", (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz")),
        ("document", (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".csv")),
        ("audio", (".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a", ".wma", ".opus")),
        ("video", (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg")),
        ("image", (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".heic", ".svg", ".ico")),
        ("exe", (".exe",)),
    )
    for ext in exts
}


def _icon_for(is_dir: bool, ext: str) -> str:
    return "folder" if is_dir else _ICON_BY_EXT.get(ext, "file")


# ---------------------------------------------------------------------------
# Directory listing
# ---------------------------------------------------------------------------

def list_directory(path: str, show_hidden: bool = False) -> dict:
    """List the contents of a directory, sorted folders-first."""
    p = pathlib.Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Path not found: {path}")
    if not p.is_dir():
        raise NotADirectoryError(f"Not a directory: {path}")

    entries = []
    hidden_count = 0
    links = 0
    try:
        with os.scandir(p) as it:
            for i, de in enumerate(it):
                if i % 500 == 0:
                    work.check()
                is_link = de.is_symlink()
                try:
                    if is_link:
                        # Following a link asks the drive it points to, which may be gone.
                        links += 1
                        is_dir, st = _link_details(de.path, links)
                    else:
                        is_dir, st = de.is_dir(), de.stat()
                except OSError:
                    is_dir, st = False, None
                entry = _entry_dict(de.name, de.path, is_dir, st, is_link)
                if not show_hidden and (entry["hidden"] or entry["system"]):
                    hidden_count += 1
                    continue
                entries.append(entry)
    except PermissionError:
        raise PermissionError(f"Windows did not allow opening {path}")
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))

    # Build breadcrumbs (from root → current)
    breadcrumbs = []
    cur = p
    while True:
        breadcrumbs.insert(0, {"name": cur.name or str(cur), "path": str(cur)})
        parent = cur.parent
        if parent == cur:
            break
        cur = parent

    return {
        "path": str(p),
        "entries": entries,
        "breadcrumbs": breadcrumbs,
        "parent": str(p.parent) if p.parent != p else None,
        "total": len(entries),
        "hidden_count": hidden_count,
        "private": is_private(str(p)),
    }


# ---------------------------------------------------------------------------
# Quick-access locations
# ---------------------------------------------------------------------------

def get_quick_access() -> list:
    """Return commonly used filesystem locations."""
    home = pathlib.Path.home()
    candidates = [
        ("Desktop",   home / "Desktop"),
        ("Documents", home / "Documents"),
        ("Downloads", home / "Downloads"),
        ("Music",     home / "Music"),
        ("Pictures",  home / "Pictures"),
        ("Videos",    home / "Videos"),
        ("OneDrive",  home / "OneDrive"),
    ]
    # These folders can sit on a network drive: one that is gone must not hide the others.
    there = drives.each([p for _, p in candidates], lambda p: p.exists())
    return [{"name": name, "path": str(p)} for (name, p), ok in zip(candidates, there) if ok]


# ---------------------------------------------------------------------------
# File-system operations
# ---------------------------------------------------------------------------

def create_folder(parent_path: str, name: str) -> dict:
    """Create a new folder inside parent_path."""
    reason = validate_file_name(name) or check_destination(parent_path)
    if reason:
        raise PermissionError(f"Cannot create folder: {reason}")
    new_dir = pathlib.Path(parent_path) / name
    new_dir.mkdir(parents=False, exist_ok=False)
    return _format_entry(new_dir)


def rename_item(path: str, new_name: str) -> dict:
    """Rename a file or folder (it stays in the same directory)."""
    reason = validate_file_name(new_name) or check_modifiable(path)
    if reason:
        raise PermissionError(f"Cannot rename: {reason}")
    p = pathlib.Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Path not found: {path}")
    new_path = p.parent / new_name
    if new_path.exists() and normalize(str(new_path)) != normalize(str(p)):
        raise PermissionError(f"Cannot rename: '{new_name}' already exists")
    p.rename(new_path)
    return _format_entry(new_path)


def _unique_target(dest: pathlib.Path, src: pathlib.Path) -> pathlib.Path:
    target = dest / src.name
    stem, suffix = (src.name, "") if src.is_dir() else (src.stem, src.suffix)
    n = 1
    while target.exists():
        target = dest / f"{stem} ({n}){suffix}"
        n += 1
    return target


def _transfer_problem(src_path: str, dest: pathlib.Path) -> str | None:
    src_norm, dest_norm = normalize(src_path), normalize(str(dest))
    if dest_norm == src_norm or dest_norm.startswith(src_norm + "\\"):
        return "cannot put a folder inside itself"
    return None


def safe_move(src: str, dst: str) -> None:
    """Move a file or folder. To another drive: copied under a temporary name and
    checked before the original goes, so being cut off never leaves half a file
    that looks finished (shutil.move would)."""
    from organiser import executor
    if executor._same_volume(src, os.path.dirname(dst)):
        shutil.move(src, dst)
        return
    whole_folder = os.path.isdir(src) and not os.path.islink(src)
    if (executor.move_tree if whole_folder else executor.move_file)(src, dst) != "moved":
        raise OSError("copied, but the original is in use and was kept")


def move_items(paths: list, destination: str) -> dict:
    """Move files/folders to the destination directory."""
    dest = pathlib.Path(destination)
    reason = check_destination(destination)
    if reason or not dest.is_dir():
        return {"moved": [], "errors": [f"Invalid destination {destination}: {reason or 'not a folder'}"]}
    moved, errors = [], []
    work.expect(len(paths))
    for i, src_path in enumerate(paths):
        if work.stopping():
            errors.append(work.left_message(len(paths) - i))
            break
        reason = check_modifiable(src_path) or _transfer_problem(src_path, dest)
        if reason:
            errors.append(f"{src_path}: {reason}")
            continue
        try:
            src = pathlib.Path(src_path)
            if normalize(str(src.parent)) == normalize(str(dest)):
                continue  # already there
            safe_move(str(src), str(_unique_target(dest, src)))
            moved.append(src_path)
            work.item_done()
        except work.Cancelled:
            errors.append(work.left_message(len(paths) - i))
            break
        except Exception as exc:
            errors.append(f"{src_path}: {exc}")
    return {"moved": moved, "errors": errors}


def copy_items(paths: list, destination: str) -> dict:
    """Copy files/folders to the destination directory."""
    dest = pathlib.Path(destination)
    reason = check_destination(destination)
    if reason or not dest.is_dir():
        return {"copied": [], "errors": [f"Invalid destination {destination}: {reason or 'not a folder'}"]}
    copied, errors = [], []
    work.expect(len(paths))
    for i, src_path in enumerate(paths):
        if work.stopping():
            errors.append(work.left_message(len(paths) - i))
            break
        reason = _transfer_problem(src_path, dest)
        if reason:
            errors.append(f"{src_path}: {reason}")
            continue
        try:
            src = pathlib.Path(src_path)
            target = _unique_target(dest, src)
            if src.is_dir():
                shutil.copytree(str(src), str(target), symlinks=True)
            else:
                shutil.copy2(str(src), str(target))
            copied.append(src_path)
            work.item_done()
        except Exception as exc:
            errors.append(f"{src_path}: {exc}")
    return {"copied": copied, "errors": errors}


def delete_items(paths: list, dry_run: bool = False) -> dict:
    """Send files/folders to the Recycle Bin."""
    result = trash_paths(paths, dry_run=dry_run)
    return {
        "dry_run": dry_run,
        "deleted": result["paths"],
        "bytes": result["bytes"],
        "skipped": result["skipped"],
        "errors": result["skipped"] + result["errors"],
    }


# ---------------------------------------------------------------------------
# File launching
# ---------------------------------------------------------------------------

def open_file(path: str) -> dict:
    """Open a file with its default application (os.startfile on Windows; platform-specific fallback on macOS/Linux)."""
    try:
        os.startfile(path)  # Windows only
        return {"opened": True}
    except AttributeError:
        # Non-Windows fallback
        import platform as _platform
        cmd = "open" if _platform.system() == "Darwin" else "xdg-open"
        subprocess.Popen([cmd, path])
        return {"opened": True}
    except Exception as exc:
        return {"opened": False, "error": str(exc)}


def open_in_explorer(path: str) -> dict:
    """Open Windows Explorer at the given path (or select the file)."""
    try:
        p = pathlib.Path(path)
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            subprocess.Popen(["explorer", str(p)])
        return {"opened": True}
    except Exception as exc:
        return {"opened": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

def search_files(root_path: str, query: str, limit: int = 200) -> list:
    """Recursively search for files/folders matching the query string."""
    root = pathlib.Path(root_path)
    query_lower = query.lower()
    results = []
    try:
        for entry in work.everything_under(root):
            if query_lower in entry.name.lower():
                results.append(_format_entry(entry))
                if len(results) >= limit:
                    break
    except (PermissionError, OSError):
        pass
    return results
