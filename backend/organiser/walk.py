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
import work
from content_search.rules import is_secret_file, skip_dir_name

from .classify import VIDEO_EXTS, kind_of, name_date, never_touch, photo_taken
from .understand import SPLIT_PART, folder_type, is_game_installer_file, video_kind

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
    "steamlibrary", "xboxgames", "gog games", "epicgames", "riot games", "ea games", "windowsapps", "wpsystem",
)
# At the root of a drive (deep check) these are Windows', programs' or the drive's own.
DRIVE_ROOT_SKIP = ("$*", "system volume information", "recovery", "perflogs", "program files*", "programdata",
                   "windows", "windows.old", "users", "documents and settings", "msocache", "boot", "efi", "esd",
                   "intel", "amd", "nvidia", "drivers", "onedrivetemp", "config.msi", "msdownld.tmp", "temp", "tmp",
                   "inetpub", "xampp", "wamp*", "python*", "cygwin*", "msys*", "android", "flutter", "src", "dev")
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
    size = count = parts = exes = 0
    latest = 0.0
    kinds: dict[str, int] = {}
    blocked = None
    program_dir = None
    top_names: list[str] = []
    video_names: list[str] = []
    stack = [path]
    while stack:
        cur = stack.pop()
        work.check(cur)
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            blocked = blocked or "part of it can't be read"
            continue
        if cur == path:
            top_names = [e.name for e in entries[:400]]
        low_names = {e.name.casefold() for e in entries}
        if program_dir is None and cur != path and (
                low_names & GAME_MARKERS or (any(n.endswith(".exe") for n in low_names)
                                            and any(n.endswith(".dll") for n in low_names))):
            program_dir = cur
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
            if SPLIT_PART.search(e.name):
                parts += 1
            if e.name.casefold().endswith((".exe", ".com", ".bat", ".cmd", ".ps1")):
                exes += 1
            if os.path.splitext(e.name)[1].lower() in VIDEO_EXTS and len(video_names) < 60:
                video_names.append(e.name)
            if count > limit:
                return {"size": size, "count": count, "latest": latest, "kinds": kinds,
                        "blocked": "too many files to move as one", "top_names": top_names}
    return {"size": size, "count": count, "latest": latest, "kinds": kinds, "blocked": blocked,
            "top_names": top_names, "video_names": video_names, "parts": parts, "program_dir": program_dir,
            "programs": exes}


def _within(path: str, roots: Iterable[str]) -> bool:
    n = safety.normalize(path)
    return any(n == safety.normalize(r) or n.startswith(safety.normalize(r).rstrip("\\") + "\\") for r in roots)


def _is_drive_root(path: str) -> bool:
    p = path.rstrip("\\/")
    return len(p) == 2 and p[1] == ":" or os.path.dirname(path.rstrip("\\/")) == path.rstrip("\\/") or path in ("/",)


# Folders that are only a category ("C:\\Movies", "Downloads\\TV Shows"): opened up so
# what is inside is filed one by one (no "Movies\\Movies\\...").
CONTAINER_NAMES = frozenset({"movies", "films", "movie", "film", "tv shows", "tv", "series", "web series", "shows",
                             "photos", "pictures", "images", "music", "songs", "videos", "documents", "docs",
                             "books", "ebooks", "courses", "games setup", "game setups", "game installers",
                             "installers", "setups", "software", "new folder"})


def _path_dirs() -> list[str]:
    return [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]


def collect(sources: list[dict], keep_folders_together: bool = True, use_photo_date: bool = True,
            game_dirs: Iterable[str] = (), private: Iterable[str] = (), skip: Iterable[str] = ()
            ) -> tuple[list[dict], list[dict]]:
    """Returns (items, left_alone). Each item: path, name, size, mtime, date, kind, source, rel, unit
    (+ folder_type for whole folders, show/title for TV and movies).

    ``sources``: {name, path, kind} with kind "library", "drive" (a whole drive,
    deep check) or "custom" (a folder the user picked). ``private``: folders the
    user marked private (each becomes one item). ``skip``: folders never
    looked into (the organised "My Files" folders, other sources)."""
    items: list[dict] = []
    left: list[dict] = []
    game_dirs = list(game_dirs)
    private = [p for p in private if p and os.path.isdir(p)]
    skip = list(skip)

    for p in private:
        problem = safety.user_scan_root_problem(p) or safety.check_modifiable(p)
        if problem:
            left.append({"path": p, "reason": f"private folder can't be moved: {problem}"})
            continue
        stats = _folder_stats(p)
        if stats.get("program_dir"):
            left.append({"path": p, "reason": "private folder holds an installed program"})
            continue
        items.append({"path": p, "name": os.path.basename(p.rstrip("\\/")), "size": stats["size"],
                      "mtime": stats["latest"], "date": stats["latest"], "kind": "other", "source": "Private",
                      "source_root": os.path.dirname(p.rstrip("\\/")), "rel": "", "unit": True,
                      "file_count": stats["count"], "folder_type": "private"})
    fence = private + skip      # never look inside these from the sources
    on_path = _path_dirs()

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
        extra = {}
        if kind == "videos":
            vk = video_kind(e.name, st.st_size)
            if vk:
                kind = vk["kind"]
                extra = {k: v for k, v in vk.items() if k != "kind"}
        elif kind in ("installers", "archives", "other") and is_game_installer_file(e.name):
            kind = "game_installers"
        date = None
        if kind in ("photos", "screenshots", "videos"):
            # best first: when the camera says it was taken, then a date in the name, then the file date
            date = (photo_taken(e.path) if use_photo_date and kind == "photos" else None) or name_date(e.name)
        date = date or st.st_mtime
        items.append({"path": e.path, "name": e.name, "size": st.st_size, "mtime": st.st_mtime, "date": date,
                      "kind": kind, "source": src["name"], "source_root": src["path"], "rel": rel, "unit": False,
                      **extra})

    for src in sources:
        root = src["path"]
        is_drive = src.get("kind") == "drive"
        if (not is_drive and safety.user_scan_root_problem(root)) or not os.path.isdir(root):
            continue
        root_n = safety.normalize(root)
        others = [f for f in fence if safety.normalize(f) != root_n]
        stack = [(root, "")]
        while stack:
            folder, rel = stack.pop()
            work.check(folder)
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
                    if is_drive and folder == root and safety.check_modifiable(e.path):
                        continue
                    add_file(e, src, rel)
                    continue
                a = _attrs(e)
                if a == -1 or a & (_HIDDEN | _SYSTEM):
                    continue
                if _within(e.path, others) or any(_within(f, [e.path]) for f in others):
                    continue           # private, already organised, or another source inside it
                if is_drive and folder == root:
                    low = e.name.casefold()
                    if any(fnmatch.fnmatchcase(low, p) for p in DRIVE_ROOT_SKIP) or \
                            safety.check_modifiable(e.path) or safety.user_scan_root_problem(e.path):
                        continue
                if keep_folders_together and e.name.casefold() in CONTAINER_NAMES and \
                        safety.normalize(e.path) != root_n:
                    stack.append((e.path, os.path.join(rel, e.name) if rel else e.name))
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
                    ftype = folder_type(e.name, stats)
                    if stats.get("program_dir") and ftype != "game_installer":
                        left.append({"path": e.path, "reason": "has an installed program or game inside "
                                     "(moving it would break it)"})
                        continue
                    if src.get("kind") != "library" and ftype != "game_installer" and (
                            stats.get("programs") or any(_within(p, [e.path]) for p in on_path)):
                        # Outside the user's own folders, tools like C:\\ffmpeg are found by their place.
                        left.append({"path": e.path, "reason": "has programs or scripts inside (other software may "
                                     "rely on where it is)"})
                        continue
                    main_kind = max(stats["kinds"], key=stats["kinds"].get) if stats["kinds"] else "other"
                    items.append({"path": e.path, "name": e.name, "size": stats["size"], "mtime": stats["latest"],
                                  "date": stats["latest"], "kind": main_kind, "source": src["name"],
                                  "source_root": root, "rel": rel, "unit": True, "file_count": stats["count"],
                                  "folder_type": ftype})
                else:
                    stack.append((e.path, os.path.join(rel, e.name) if rel else e.name))
    return items, left
