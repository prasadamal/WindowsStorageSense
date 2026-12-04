r"""
Safety rules: hardcoded and non-negotiable.

Every path the app deletes, moves or renames goes through
``check_modifiable()``. No user setting can relax these rules.

There are two kinds of protection:

* **Protected trees.** Nothing at or below these locations may be modified:
  ``C:\Windows``, ``Program Files``, ``System Volume Information``,
  ``$Recycle.Bin``, the app's own data folder, and so on.
* **Protected locations.** The location itself may not be deleted, moved or
  renamed, but things *inside* it may be. Examples: drive roots, ``C:\Users``,
  the user's profile and library folders, ``AppData``, ``ProgramData``, and
  shared vendor folders such as ``AppData\Roaming\Microsoft``.

Paths are normalised before comparison: separators are unified, ``\\?\``
prefixes stripped, ``..`` collapsed and case folded. On Windows, symlinks,
junctions and 8.3 short names (``PROGRA~1``) are resolved as well, so none of
them can be used to slip past a rule.

All locations are derived from environment variables at call time, so the
same rules can be exercised by the test-suite on any OS.
"""

from __future__ import annotations

import ntpath
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

IS_WINDOWS = sys.platform == "win32"

# Folders in the user profile that must never be removed themselves.
LIBRARY_FOLDERS = (
    "Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos",
    "OneDrive", "Favorites", "Contacts", "Links", "Saved Games", "Searches",
    "3D Objects",
)

# Vendor folders inside AppData / ProgramData that many programs share.
# An uninstaller "leftover" match must never take one of these out.
SHARED_VENDOR_FOLDERS = (
    "Microsoft", "Packages", "Programs", "Temp", "Windows", "Package Cache",
)

# Names directly under any drive root that are always off limits.
DRIVE_ROOT_SYSTEM_NAMES = (
    "$recycle.bin", "system volume information", "recovery", "boot",
    "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr",
    "$windows.~bt", "$windows.~ws", "$winreagent",
)


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

def normalize(path: str) -> str:
    """Return a canonical, case-folded Windows-style form of *path*."""
    p = str(path).replace("/", "\\")
    if p.startswith("\\\\?\\UNC\\"):
        p = "\\\\" + p[8:]
    elif p.startswith("\\\\?\\") or p.startswith("\\\\.\\"):
        p = p[4:]
    p = ntpath.normpath(p)
    _, rest = ntpath.splitdrive(p)
    if rest not in ("", "\\"):
        p = p.rstrip("\\")
    return p.casefold()


def _is_within(path_norm: str, root_norm: str) -> bool:
    if path_norm == root_norm:
        return True
    prefix = root_norm if root_norm.endswith("\\") else root_norm + "\\"
    return path_norm.startswith(prefix)


def _is_strictly_within(path_norm: str, root_norm: str) -> bool:
    return path_norm != root_norm and _is_within(path_norm, root_norm)


def _candidates(path: str, resolve: bool = True) -> set[str]:
    """The path as given plus, where the OS can tell us, its resolved target."""
    result = {normalize(path)}
    if resolve:
        try:
            if os.path.isabs(path):
                result.add(normalize(os.path.realpath(path)))
        except (OSError, ValueError):
            pass
    return result


def is_absolute(path: str) -> bool:
    if not path:
        return False
    p = str(path).replace("/", "\\")
    return ntpath.isabs(p) or os.path.isabs(path)


# ---------------------------------------------------------------------------
# Well-known locations (computed at call time)
# ---------------------------------------------------------------------------

def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value else default


def _system_drive() -> str:
    return _env("SystemDrive", "C:")


def user_home() -> str:
    return _env("USERPROFILE", str(Path.home()))


def app_data_dir() -> str:
    """The app's own data folder (database, logs). Kept in sync with database.py."""
    return os.getenv(
        "APP_DATA_DIR",
        str(Path.home() / "AppData" / "Local" / "WindowsStorageSense"),
    )


def protected_trees() -> list[str]:
    sd = _system_drive()
    return [
        _env("SystemRoot", sd + "\\Windows"),
        sd + "\\Windows",
        _env("ProgramFiles", sd + "\\Program Files"),
        _env("ProgramFiles(x86)", sd + "\\Program Files (x86)"),
        _env("ProgramW6432", sd + "\\Program Files"),
        app_data_dir(),
    ]


def protected_locations() -> list[str]:
    sd = _system_drive()
    home = user_home()
    appdata = _env("APPDATA", home + "\\AppData\\Roaming")
    local = _env("LOCALAPPDATA", home + "\\AppData\\Local")
    locallow = home + "\\AppData\\LocalLow"
    programdata = _env("ProgramData", sd + "\\ProgramData")

    locations = [
        sd + "\\Users",
        home,
        _env("PUBLIC", sd + "\\Users\\Public"),
        home + "\\AppData",
        appdata,
        local,
        locallow,
        programdata,
        _env("TEMP", local + "\\Temp"),
        _env("TMP", local + "\\Temp"),
        _env("OneDrive", home + "\\OneDrive"),
    ]
    locations += [home + "\\" + name for name in LIBRARY_FOLDERS]
    for base in (appdata, local, locallow, programdata):
        locations += [base + "\\" + name for name in SHARED_VENDOR_FOLDERS]
    return locations


_ENV_KEYS = (
    "SystemDrive", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
    "APP_DATA_DIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "ProgramData", "PUBLIC",
    "TEMP", "TMP", "OneDrive",
)


@lru_cache(maxsize=8)
def _rules_for(_env_key: tuple) -> tuple[tuple[str, ...], frozenset[str]]:
    trees = tuple(normalize(t) for t in protected_trees())
    locations = frozenset(normalize(loc) for loc in protected_locations())
    return trees, locations


def _rules() -> tuple[tuple[str, ...], frozenset[str]]:
    """Normalised (trees, locations), cached until a relevant env var changes."""
    key = tuple(os.environ.get(k) for k in _ENV_KEYS) + (str(Path.home()),)
    return _rules_for(key)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

def _is_drive_root(path_norm: str) -> bool:
    drive, rest = ntpath.splitdrive(path_norm)
    if drive:
        return rest in ("", "\\")
    return path_norm == "\\"


def _in_drive_root_system_area(path_norm: str) -> bool:
    drive, rest = ntpath.splitdrive(path_norm)
    first = rest.lstrip("\\").split("\\", 1)[0]
    return bool(first) and first in DRIVE_ROOT_SYSTEM_NAMES


def is_protected_tree(path: str, resolve: bool = True) -> bool:
    """True if *path* is inside a location that must never be modified.

    Scanners use this (with ``resolve=False``, as they skip links themselves)
    to decide which directories to skip entirely.
    """
    trees, _ = _rules()
    for cand in _candidates(path, resolve):
        if _in_drive_root_system_area(cand):
            return True
        if any(_is_within(cand, t) for t in trees):
            return True
    return False


def check_modifiable(path: str, allow_inside: Iterable[str] = ()) -> Optional[str]:
    """Return ``None`` if *path* may be deleted / moved / renamed, else a reason.

    *allow_inside* lists directories whose **contents** a caller is explicitly
    allowed to clean (e.g. ``C:\\Windows\\Temp`` for the junk cleaner). The
    directories themselves stay protected.
    """
    if not path or not is_absolute(path):
        return "not an absolute path"

    allowed = [normalize(a) for a in allow_inside]
    trees, locations = _rules()

    for cand in _candidates(path):
        if _is_drive_root(cand):
            return "drive roots cannot be modified"
        if cand in locations:
            return "protected folder: it can be cleaned out but not removed itself"
        if any(_is_strictly_within(cand, a) for a in allowed):
            continue
        if _in_drive_root_system_area(cand):
            return "protected system location"
        if any(_is_within(cand, t) for t in trees):
            return "protected system location"
    return None


def is_blocked_path(path: str) -> bool:
    """True if *path* must not be deleted, moved or renamed."""
    return check_modifiable(path) is not None


def check_destination(path: str) -> Optional[str]:
    """Return a reason if files may not be created / moved / copied *into* path."""
    if not path or not is_absolute(path):
        return "not an absolute path"
    if is_protected_tree(path):
        return "protected system location"
    return None


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------

def enforce_extended_path(path: str) -> str:
    r"""Prepend the ``\\?\`` prefix for paths longer than 260 characters (Windows)."""
    if IS_WINDOWS and len(path) > 260 and not path.startswith("\\\\?\\"):
        return "\\\\?\\" + path
    return path


_INVALID_NAME_CHARS = set('<>:"/\\|?*') | {chr(i) for i in range(32)}
_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def validate_file_name(name: str) -> Optional[str]:
    """Return a reason if *name* is not a valid single Windows file name."""
    if not name or not name.strip():
        return "name is empty"
    if name in (".", ".."):
        return "invalid name"
    if any(ch in _INVALID_NAME_CHARS for ch in name):
        return 'name contains a character that is not allowed (\\ / : * ? " < > |)'
    if name.endswith((" ", ".")):
        return "name cannot end with a space or a dot"
    if name.split(".", 1)[0].casefold() in _RESERVED_NAMES:
        return "name is reserved by Windows"
    if len(name) > 255:
        return "name is too long"
    return None


# ---------------------------------------------------------------------------
# Walking a user-chosen folder for files to tidy up
# ---------------------------------------------------------------------------

# Folders that hold application data rather than the user's own files. Tidy-up
# scans (empty folders, media organizing) never descend into them: moving or
# removing anything inside would break the app that owns it.
USER_SCAN_SKIP_NAMES = frozenset({
    "appdata", "programdata", "node_modules", "$recycle.bin",
    "system volume information", "windowsapps", "steamapps",
})
_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_SYSTEM = 0x4


def _skipped_name(name: str) -> bool:
    name = name.casefold()
    return name.startswith(".") or name in USER_SCAN_SKIP_NAMES


def skip_in_user_scan(entry: os.DirEntry) -> bool:
    """True if a tidy-up scan must not descend into directory *entry*."""
    if _skipped_name(entry.name):
        return True
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        if attrs & (_FILE_ATTRIBUTE_HIDDEN | _FILE_ATTRIBUTE_SYSTEM):
            return True
    except OSError:
        return True
    return is_protected_tree(entry.path, resolve=False)


def _app_data_roots() -> list[str]:
    home = user_home()
    return [
        home + "\\AppData",
        _env("APPDATA", home + "\\AppData\\Roaming"),
        _env("LOCALAPPDATA", home + "\\AppData\\Local"),
        _env("ProgramData", _system_drive() + "\\ProgramData"),
    ]


def user_scan_root_problem(path: str) -> Optional[str]:
    """Return a reason if *path* must not be the starting folder of a tidy-up scan."""
    if not is_absolute(path):
        return "not an absolute path"
    if is_protected_tree(path):
        return "system or program folder"
    norm = normalize(path)
    if any(_is_within(norm, normalize(r)) for r in _app_data_roots()):
        return "application data folder"
    # AppData / ProgramData are matched by location above, not by name, so a
    # folder that merely sits under a profile copied from another PC still works.
    _, rest = ntpath.splitdrive(norm)
    parts = [p for p in rest.split("\\") if p and p not in ("appdata", "programdata")]
    if any(_skipped_name(part) for part in parts):
        return "hidden, package or application folder"
    return None
