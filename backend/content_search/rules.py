r"""
What the search index may look at.

Hard rules (no setting can relax them):

* never system or program folders, or the app's own data (``safety.py``);
* never AppData / ProgramData, hidden or system folders, ``node_modules``,
  ``.git``, virtual environments, build output, browser profiles;
* never secret files: ``.env``, keys and certificates, password-manager
  vaults, SSH keys, crypto wallets.

On top of that the user chooses folders, can exclude any path, and sets a
maximum file size.
"""

from __future__ import annotations

import fnmatch
import ntpath
import os
from typing import Iterable, Optional

import safety

# Directory names never descended into (compared case-insensitively).
SKIP_DIR_NAMES = frozenset({
    "appdata", "programdata", "node_modules", ".git", ".hg", ".svn", "__pycache__",
    "venv", ".venv", "env", ".env", "virtualenv", ".tox", ".mypy_cache", ".pytest_cache",
    "site-packages", "dist-packages", "bower_components", ".gradle", ".m2", ".nuget",
    "build", "dist", "out", "target", "bin", "obj", ".next", ".nuxt", ".cache", ".idea",
    ".vs", ".vscode", "$recycle.bin", "system volume information", "windowsapps",
    "steamapps", "my games",
    # Browser profiles (Chrome/Edge "User Data", Firefox "Profiles") hold
    # cookies and saved passwords.
    "user data", "profiles", "mozilla", "thunderbird",
    # Password managers and wallets that keep their data in user folders.
    "keepass", "keepassxc", "1password", "bitwarden", "lastpass", "dashlane",
    "electrum", "exodus", "wallets", ".bitcoin", ".ethereum", "metamask",
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker",
})

# Secret files: names or glob patterns (case-insensitive).
SECRET_PATTERNS = (
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.pfx", "*.p12", "*.p8", "*.jks",
    "*.keystore", "*.kdbx", "*.kdb", "*.agilekeychain", "*.opvault", "*.1pif",
    "*.psafe3", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*.ppk", "*.ovpn",
    "wallet.dat", "*.wallet", "keystore", "utc--*", "*.gpg", "*.asc", "*.sig",
    "credentials", "credentials.*", ".netrc", "_netrc", ".npmrc", ".pypirc",
    ".git-credentials", "secrets.*", "*.secret", "*.secrets", "known_hosts",
    "authorized_keys", "*.crt", "*.cer", "*.der", "*.p7b", "*.keychain",
    "*.keychain-db", "login.keychain*", "*.rdp",
)

LIBRARY_DEFAULTS = ("Documents", "Desktop", "Downloads", "Pictures")

_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_SYSTEM = 0x4


def is_secret_file(name: str) -> bool:
    low = name.casefold()
    return any(fnmatch.fnmatchcase(low, pat) for pat in SECRET_PATTERNS)


def skip_dir_name(name: str) -> bool:
    low = name.casefold()
    return low.startswith(".") or low.startswith("$") or low in SKIP_DIR_NAMES


def _hidden(entry: os.DirEntry) -> bool:
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return True
    return bool(attrs & (_FILE_ATTRIBUTE_HIDDEN | _FILE_ATTRIBUTE_SYSTEM))


_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


def _is_link(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
    return tag == _IO_REPARSE_TAG_MOUNT_POINT  # NTFS junction (Python 3.11 has no is_junction)


def is_excluded(path: str, excluded: Iterable[str]) -> bool:
    norm = safety.normalize(path)
    for ex in excluded:
        ex_norm = safety.normalize(ex)
        if norm == ex_norm or norm.startswith(ex_norm.rstrip("\\") + "\\"):
            return True
    return False


def root_problem(path: str) -> Optional[str]:
    """Reason a folder may not be indexed at all, or None if it may."""
    if not path or not safety.is_absolute(path):
        return "not an absolute path"
    if safety.is_protected_tree(path):
        return "system or program folder"
    norm = safety.normalize(path)
    for root in safety._app_data_roots():
        if safety._is_within(norm, safety.normalize(root)):
            return "application data folder"
    _, rest = ntpath.splitdrive(norm)
    parts = [p for p in rest.split("\\") if p]
    if not parts:
        return "a whole drive is too broad: choose folders"
    # AppData / ProgramData are matched by *location* above (the real ones);
    # a folder that merely sits under some other "AppData" name is judged
    # by its other parts, like safety.user_scan_root_problem does.
    if any(skip_dir_name(p) for p in parts if p not in ("appdata", "programdata")):
        return "hidden, package, browser-profile or app folder"
    if norm in (safety.normalize(safety.user_home()), safety.normalize(safety._system_drive() + "\\Users")):
        return "the whole user profile is too broad: choose folders inside it"
    return None


def skip_dir(entry: os.DirEntry, excluded: Iterable[str]) -> bool:
    if skip_dir_name(entry.name):
        return True
    try:
        # Links and junctions could loop or lead outside the chosen folders.
        if _is_link(entry):
            return True
    except OSError:
        return True
    if _hidden(entry):
        return True
    if os.path.isfile(os.path.join(entry.path, ".adukku-private")):
        return True    # the user's Private folder (private_area.py)
    if safety.is_protected_tree(entry.path, resolve=False):
        return True
    return is_excluded(entry.path, excluded)


def skip_file(entry: os.DirEntry, excluded: Iterable[str]) -> Optional[str]:
    """Reason to leave a file out entirely (not even its name), or None."""
    if is_secret_file(entry.name):
        return "secret"
    try:
        if entry.is_symlink():
            return "link"
    except OSError:
        return "unreadable"
    if entry.name.startswith("~$"):
        return "office lock file"
    if _hidden(entry):
        return "hidden"
    if is_excluded(entry.path, excluded):
        return "excluded"
    return None


def default_folders() -> list[str]:
    """Documents, Desktop, Downloads and Pictures, following OneDrive redirection."""
    home = safety.user_home()
    found: list[str] = []
    redirected = _shell_folders()
    for name in LIBRARY_DEFAULTS:
        candidates = []
        if name in redirected:
            candidates.append(redirected[name])
        onedrive = os.environ.get("OneDrive")
        if onedrive:
            candidates.append(os.path.join(onedrive, name))
        candidates.append(os.path.join(home, name))
        for c in candidates:
            if c and os.path.isdir(c) and c not in found and root_problem(c) is None:
                found.append(c)
                break
    return found


def _shell_folders() -> dict[str, str]:
    """Where Windows really keeps the library folders (they may be on OneDrive or D:)."""
    if os.name != "nt":
        return {}
    try:
        import winreg
    except ImportError:
        return {}
    keys = {"Documents": "Personal", "Desktop": "Desktop", "Pictures": "My Pictures",
            "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            for name, value_name in keys.items():
                try:
                    value, _ = winreg.QueryValueEx(k, value_name)
                    out[name] = os.path.expandvars(value)
                except OSError:
                    pass
    except OSError:
        pass
    return out
