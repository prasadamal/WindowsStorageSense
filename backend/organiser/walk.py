"""
Finding what to organise, safely.

For each chosen source folder (Documents, Downloads, Pictures...):

* loose files become items;
* sub-folders become **whole-folder items** ("keep folders together", the
  default), or are opened up and their files sorted (when switched off);
* some folders are **never moved**: app-owned folders (Outlook files, game
  saves, Visual Studio...), software projects (.git, package.json...),
  folders holding programs (.exe with .dll), installed games, links/junctions,
  hidden and system folders;
* some files are **never moved**: shortcuts, settings, mail stores, temporary
  and half-downloaded files, Office lock files, OneDrive online-only files,
  hidden/system files.
"""

from __future__ import annotations

import fnmatch
import os
from typing import Iterable, Optional

import safety
from content_search.rules import is_secret_file, skip_dir_name

from .classify import kind_of, name_date, never_touch, photo_taken

LIBRARY_SOURCES = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")
DEFAULT_ON = ("Documents", "Downloads", "Pictures", "Videos", "Music")

APP_FOLDER_PATTERNS = (
    "my games", "outlook files", "onenote notebooks", "custom office templates", "visual studio*", "sql server management studio*",
    "windowspowershell", "powershell", "wsl", "github", "source", "repos", "arduino", "zoom", "whatsapp", "obs", "sharex",
    "rockstar games", "electronic arts", "bioware", "ubisoft", "ea games", "battlefield*", "call of duty*", "fifa*",
    "the witcher*", "euro truck simulator*", "american truck simulator*", "minecraft*", "roblox", "epic games",
    "my music", "my pictures", "my videos", "sound recordings", "fax", "scanned documents", "inbound", "camera roll",
    "saved pictures", "anydesk", "teamviewer", "bluestacks*", "android*", "virtual machines", "vmware*", "virtualbox vms",
    "adobe", "autodesk", "matlab", "fl studio", "image-line", "native instruments", "steam", "battle.net", "riot games",
    "nvidia*", "amd", "intel", "dell", "hp", "lenovo", "asus", "acer", "msi", "corsair", "logitech", "razer",
)
PROJECT_MARKERS = frozenset({".git", ".hg", ".svn", "package.json", "pyproject.toml", "setup.py", "requirements.txt",
                             "cargo.toml", "go.mod", "pom.xml", "build.gradle", "cmakelists.txt", "makefile",
                             "node_modules", ".vscode", ".idea", "gemfile", "composer.json", ".venv", "venv"})
PROJECT_EXT_MARKERS = (".sln", ".csproj", ".vcxproj", ".xcodeproj", ".uproject", ".godot", ".unity")
GAME_MARKERS = frozenset({"steam_appid.txt", "steam_api.dll", "steam_api64.dll", "unityplayer.dll", "gameassembly.dll",
                          "unins000.exe", "uninstall.exe"})

_HIDDEN = 0x2
_SYSTEM = 0x4
_CLOUD_ONLY = 0x00001000 | 0x00040000 | 0x00400000
_JUNCTION = 0xA0000003


def _attrs(entry: os.DirEntry) -> int:
    try:
        return getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return -1


def is_link(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == _JUNCTION
    except OSError:
        return True


def source_folders(home: str, onedrive: Optional[str] = None, shell: Optional[dict] = None) -> list[dict]:
    """The user's library folders (following OneDrive/relocation) as {name, path, default_on}."""
    shell = shell or {}
    out = []
    for name in LIBRARY_SOURCES:
        candidates = [shell.get(name), os.path.join(onedrive, name) if onedrive else None, os.path.join(home, name)]
        for c in candidates:
            if c and os.path.isdir(c):
                out.append({"name": name, "path": c, "default_on": name in DEFAULT_ON})
                break
    return out


def folder_problem(path: str, name: str, game_dirs: Iterable[str] = ()) -> Optional[str]:
    """Why a sub-folder must stay where it is (None = it may move)."""
    low = name.casefold()
    if skip_dir_name(name):
        return "app or package folder"
    if any(fnmatch.fnmatchcase(low, p) for p in APP_FOLDER_PATTERNS):
        return "belongs to an app or game (moving it would break it)"
    norm = safety.normalize(path)
    for g in game_dirs:
        gn = safety.normalize(g)
        if norm == gn or norm.startswith(gn + "\\") or gn.startswith(norm + "\\"):
            return "installed game"
    try:
        with os.scandir(path) as it:
            names = []
            for i, e in enumerate(it):
                if i > 400:
                    break
                names.append(e.name.casefold())
    except OSError:
        return "can't be read"
    s = set(names)
    if s & PROJECT_MARKERS or any(n.endswith(PROJECT_EXT_MARKERS) for n in names):
        return "software project (moving it could break it)"
    if s & GAME_MARKERS:
        return "installed program or game"
    exes = [n for n in names if n.endswith(".exe")]
    if exes and any(n.endswith(".dll") for n in names):
        return "installed program"
    return None


def _folder_stats(path: str, limit: int = 200_000) -> dict:
    size = count = 0
    latest = 0.0
    kinds: dict[str, int] = {}
    blocked = None
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            blocked = blocked or "part of it can't be read"
            continue
        for e in entries:
            if is_link(e):
                blocked = blocked or "contains a link or junction"
                continue
            a = _attrs(e)
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if a != -1 and a & _CLOUD_ONLY:
                blocked = blocked or "has OneDrive online-only files"
            if never_touch(e.name) and e.name.casefold() not in ("desktop.ini", "thumbs.db"):
                if os.path.splitext(e.name)[1].lower() in (".pst", ".ost", ".db", ".lock"):
                    blocked = blocked or "holds app data files"
            count += 1
            size += st.st_size
            latest = max(latest, st.st_mtime)
            k = kind_of(e.name, cur)
            kinds[k] = kinds.get(k, 0) + st.st_size
            if count > limit:
                return {"size": size, "count": count, "latest": latest, "kinds": kinds, "blocked": "too many files to move as one"}
    return {"size": size, "count": count, "latest": latest, "kinds": kinds, "blocked": blocked}


def collect(sources: list[dict], keep_folders_together: bool = True, use_photo_date: bool = True,
            game_dirs: Iterable[str] = ()) -> tuple[list[dict], list[dict]]:
    """Returns (items, left_alone). Each item: path, name, size, mtime, date, kind, source, rel, unit."""
    items: list[dict] = []
    left: list[dict] = []
    game_dirs = list(game_dirs)

    def add_file(e: os.DirEntry, src: dict, rel: str) -> None:
        if never_touch(e.name) or is_secret_file(e.name):
            return
        a = _attrs(e)
        if a == -1 or a & (_HIDDEN | _SYSTEM):
            return
        if a & _CLOUD_ONLY:
            left.append({"path": e.path, "reason": "OneDrive online-only file (moving it would download it)"})
            return
        if safety.check_modifiable(e.path) is not None:
            return
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            return
        kind = kind_of(e.name, os.path.dirname(e.path))
        date = None
        if kind in ("photos", "screenshots", "videos"):
            # best first: when the camera says it was taken, then a date in the name, then the file date
            date = (photo_taken(e.path) if use_photo_date and kind == "photos" else None) or name_date(e.name)
        date = date or st.st_mtime
        items.append({"path": e.path, "name": e.name, "size": st.st_size, "mtime": st.st_mtime, "date": date,
                      "kind": kind, "source": src["name"], "source_root": src["path"], "rel": rel, "unit": False})

    for src in sources:
        root = src["path"]
        if safety.user_scan_root_problem(root) or not os.path.isdir(root):
            continue
        stack = [(root, "")]
        while stack:
            folder, rel = stack.pop()
            try:
                with os.scandir(folder) as it:
                    entries = list(it)
            except OSError:
                continue
            for e in entries:
                if is_link(e):
                    if folder == root:
                        left.append({"path": e.path, "reason": "link or junction"})
                    continue
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if not is_dir:
                    add_file(e, src, rel)
                    continue
                a = _attrs(e)
                if a == -1 or a & (_HIDDEN | _SYSTEM):
                    continue
                problem = folder_problem(e.path, e.name, game_dirs)
                if problem:
                    left.append({"path": e.path, "reason": problem})
                    continue
                if keep_folders_together:
                    stats = _folder_stats(e.path)
                    if stats["blocked"]:
                        left.append({"path": e.path, "reason": stats["blocked"]})
                        continue
                    if not stats["count"]:
                        continue
                    main_kind = max(stats["kinds"], key=stats["kinds"].get) if stats["kinds"] else "other"
                    items.append({"path": e.path, "name": e.name, "size": stats["size"], "mtime": stats["latest"],
                                  "date": stats["latest"], "kind": main_kind, "source": src["name"],
                                  "source_root": root, "rel": rel, "unit": True, "file_count": stats["count"]})
                else:
                    stack.append((e.path, os.path.join(rel, e.name) if rel else e.name))
    return items, left
