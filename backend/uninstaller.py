"""
Smart Uninstaller: reads installed apps from the Windows registry,
calculates real folder sizes, estimates the last-used date, and runs the
app's own uninstaller.

After an uninstall it looks for leftover folders in AppData / ProgramData.

Safety:
* The uninstall command is always read from the registry by the backend.
  A command supplied by the client is never executed.
* Leftovers are matched on the *whole* app name (or its install folder name),
  never on single words, so shared folders such as ``AppData\\Roaming\\Microsoft``
  can never be offered for deletion. A missed leftover is harmless; a
  wrong match is not.
* Leftover deletion re-derives the leftover list on the server and only
  removes paths that are on it, and only once the app is no longer installed.
"""

from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime, timezone
from typing import Optional

try:
    import winreg
    HAS_WINREG = True
except ImportError:  # non-Windows (tests, development)
    winreg = None
    HAS_WINREG = False

from safety import check_modifiable
from trash import path_size, trash_paths


def _uninstall_keys() -> list:
    if not HAS_WINREG:
        return []
    return [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]


# ---------------------------------------------------------------------------
# Registry helpers
# ---------------------------------------------------------------------------

def _read_reg_str(key, name: str, default: str = "") -> str:
    try:
        val, _ = winreg.QueryValueEx(key, name)
        return str(val)
    except OSError:
        return default


def _read_reg_int(key, name: str, default: int = 0) -> int:
    try:
        val, _ = winreg.QueryValueEx(key, name)
        return int(val)
    except (OSError, ValueError, TypeError):
        return default


def _iter_registered_apps():
    """Yield one dict per visible entry in the Uninstall registry keys."""
    for hive, key_path in _uninstall_keys():
        try:
            with winreg.OpenKey(hive, key_path) as key:
                i = 0
                while True:
                    try:
                        subkey_name = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(key, subkey_name) as subkey:
                            name = _read_reg_str(subkey, "DisplayName")
                            if not name:
                                continue
                            if _read_reg_int(subkey, "SystemComponent") == 1:
                                continue
                            yield {
                                "name": name,
                                "install_location": _read_reg_str(subkey, "InstallLocation").strip('"'),
                                "uninstall_cmd": _read_reg_str(subkey, "UninstallString"),
                                "publisher": _read_reg_str(subkey, "Publisher"),
                                "install_date": _read_reg_str(subkey, "InstallDate"),
                                "estimated_size_kb": _read_reg_int(subkey, "EstimatedSize"),
                            }
                    except OSError:
                        continue
        except OSError:
            continue


def _find_registered_app(app_name: str) -> Optional[dict]:
    for app in _iter_registered_apps():
        if app["name"] == app_name:
            return app
    return None


def _dir_size(path: str) -> int:
    return path_size(path) if path and os.path.isdir(path) else 0


def _get_exe_last_used(install_location: str) -> Optional[str]:
    """Estimate last-used from the most recently accessed .exe in the install folder."""
    if not install_location or not os.path.isdir(install_location):
        return None
    latest = 0.0
    for root, _, files in os.walk(install_location):
        for f in files:
            if f.lower().endswith(".exe"):
                try:
                    latest = max(latest, os.path.getatime(os.path.join(root, f)))
                except OSError:
                    pass
    if latest == 0:
        return None
    return datetime.fromtimestamp(latest, tz=timezone.utc).isoformat()


def list_installed_apps() -> list[dict]:
    if not HAS_WINREG:
        raise RuntimeError("The uninstaller is only available on Windows")
    apps = []
    seen: set[str] = set()
    for app in _iter_registered_apps():
        if app["name"] in seen:
            continue
        seen.add(app["name"])
        loc = app["install_location"]
        apps.append({
            "name": app["name"],
            "install_location": loc,
            "publisher": app["publisher"],
            "install_date": app["install_date"],
            "estimated_size_bytes": app["estimated_size_kb"] * 1024,
            "real_size_bytes": _dir_size(loc),
            "last_used": _get_exe_last_used(loc),
            "has_uninstaller": bool(app["uninstall_cmd"]),
        })
    return sorted(apps, key=lambda a: a.get("real_size_bytes", 0), reverse=True)


_MSI_MODIFY = re.compile(r"(msiexec(?:\.exe)?\s+)/i(\s*\{)", re.IGNORECASE)


def normalize_uninstall_command(cmd: str) -> str:
    """MSI entries often say ``MsiExec.exe /I{GUID}`` (modify); uninstall is ``/X``."""
    return _MSI_MODIFY.sub(r"\1/X\2", cmd.strip())


def uninstall_app(app_name: str) -> dict:
    """Run the registered Windows uninstaller for *app_name*."""
    if not HAS_WINREG:
        return {"success": False, "error": "The uninstaller is only available on Windows"}
    app = _find_registered_app(app_name)
    if app is None:
        return {"success": False, "error": "App not found in the list of installed programs"}
    cmd = app["uninstall_cmd"]
    if not cmd:
        return {"success": False, "error": "This app does not register an uninstaller"}
    try:
        # UninstallString is a full command line as written by the app's
        # installer (quoted path plus arguments), so it is run through the shell.
        result = subprocess.run(
            normalize_uninstall_command(cmd),
            shell=True,
            capture_output=True,
            text=True,
            timeout=1800,
        )
        return {
            "success": result.returncode == 0,
            "returncode": result.returncode,
            "stdout": result.stdout[-2000:],
            "stderr": result.stderr[-2000:],
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Uninstall timed out"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# Leftovers
# ---------------------------------------------------------------------------

_VERSION_OR_ARCH = re.compile(
    r"(\(.*?\)|\[.*?\]|\bv?\d+(?:\.\d+)+\b|\b(?:x64|x86|amd64|arm64|64-bit|32-bit)\b)",
    re.IGNORECASE,
)

# Names that are too generic to identify a single app's folder.
_GENERIC_NAMES = {
    "", "microsoft", "windows", "google", "mozilla", "adobe", "apple", "intel",
    "nvidia", "amd", "realtek", "hp", "dell", "lenovo", "common", "shared",
    "programs", "packages", "temp", "tmp", "cache", "data", "bin", "app", "apps",
    "update", "updater", "setup", "installer", "tools", "users", "user", "local",
    "roaming", "programdata", "program files", "appdata",
}


def _compact(name: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", name.casefold())


def _strip_generic(keys: set[str]) -> set[str]:
    generic = {_compact(g) for g in _GENERIC_NAMES}
    return {k for k in keys if len(k) >= 3 and k not in generic}


def leftover_name_keys(app_name: str, install_location: str = "", publisher: str = "") -> set[str]:
    """Compact folder names that identify *app_name*'s own top-level folders.

    Only whole-name matches: "Microsoft Teams" gives "microsoftteams", never
    "microsoft". The *publisher* argument is accepted for symmetry and unused.
    """
    keys = {_compact(app_name), _compact(_VERSION_OR_ARCH.sub(" ", app_name))}
    if install_location:
        base = os.path.basename(os.path.normpath(install_location.replace("\\", os.sep)))
        keys.add(_compact(base))
    return _strip_generic(keys)


def vendor_folder_keys(app_name: str, publisher: str = "") -> set[str]:
    """Folder names that may be the app vendor's folder (e.g. "Microsoft")."""
    out = set()
    if publisher:
        out.add(_compact(publisher))
        out.add(_compact(publisher.split()[0]))
        out.add(_compact(re.sub(r"\b(inc|llc|ltd|corp|corporation|gmbh|co)\b\.?", "", publisher,
                                flags=re.IGNORECASE)))
    words = app_name.split()
    if len(words) > 1:
        out.add(_compact(words[0]))
    return {k for k in out if k}


def nested_name_keys(app_name: str, vendor_keys: set[str]) -> set[str]:
    """Names to look for *inside* a vendor folder: the full name, or the name
    without the vendor word ("Microsoft Teams" -> "Teams")."""
    cleaned = _VERSION_OR_ARCH.sub(" ", app_name)
    keys = {_compact(app_name), _compact(cleaned)}
    for candidate in (app_name, cleaned):
        words = candidate.split()
        if len(words) > 1 and _compact(words[0]) in vendor_keys:
            keys.add(_compact(" ".join(words[1:])))
    return _strip_generic(keys)


def _search_bases() -> list[str]:
    home = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    return [
        os.environ.get("APPDATA", os.path.join(home, "AppData", "Roaming")),
        os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local")),
        os.path.join(home, "AppData", "LocalLow"),
        os.environ.get("ProgramData", r"C:\ProgramData"),
    ]


def _scan_for_leftovers(app_name: str, publisher: str, install_location: str) -> list[str]:
    top_keys = leftover_name_keys(app_name)
    vendors = vendor_folder_keys(app_name, publisher)
    inner_keys = nested_name_keys(app_name, vendors)
    found: list[str] = []

    def consider(path: str) -> None:
        if check_modifiable(path) is None and path not in found:
            found.append(path)

    for base in _search_bases():
        if not os.path.isdir(base):
            continue
        try:
            entries = list(os.scandir(base))
        except OSError:
            continue
        for entry in entries:
            ck = _compact(entry.name)
            if ck in top_keys:
                consider(entry.path)
            elif ck in vendors and entry.is_dir(follow_symlinks=False):
                # e.g. AppData\Roaming\<Vendor>\<App>
                try:
                    for child in os.scandir(entry.path):
                        if _compact(child.name) in inner_keys:
                            consider(child.path)
                except OSError:
                    continue

    # The install folder itself, but only if its name matches the app. A broken
    # registry entry pointing at a parent folder (e.g. D:\Games) must not match.
    if install_location and os.path.isdir(install_location):
        base = os.path.basename(os.path.normpath(install_location.replace("\\", os.sep)))
        if _compact(base) in top_keys | inner_keys:
            consider(install_location)
    return found


def _registry_leftovers(keys: set[str]) -> list[dict]:
    if not HAS_WINREG:
        return []
    out: list[dict] = []
    for hive, label in ((winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")):
        try:
            with winreg.OpenKey(hive, "SOFTWARE") as key:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    i += 1
                    if _compact(sub) in keys:
                        out.append({"hive": label, "path": f"SOFTWARE\\{sub}"})
        except OSError:
            continue
    return out


def find_leftovers(app_name: str, install_location: str = "", publisher: str = "") -> dict:
    """Find leftovers for review. Nothing is deleted here.

    Pass *publisher* when known: after an uninstall the registry entry (and
    with it the publisher) is usually gone.
    """
    registered = _find_registered_app(app_name)
    if registered:
        publisher = publisher or registered["publisher"]
        install_location = install_location or registered["install_location"]

    paths = _scan_for_leftovers(app_name, publisher, install_location)
    files = [
        {"path": p, "is_dir": os.path.isdir(p), "size_bytes": path_size(p)}
        for p in paths
    ]
    keys = leftover_name_keys(app_name) | nested_name_keys(
        app_name, vendor_folder_keys(app_name, publisher))
    return {
        "app_name": app_name,
        "publisher": publisher,
        "still_installed": registered is not None,
        "leftover_files": files,
        "leftover_registry_keys": _registry_leftovers(keys),
        "total_leftover_bytes": sum(f["size_bytes"] for f in files),
    }


def delete_leftovers(app_name: str, paths: list[str], install_location: str = "",
                     publisher: str = "", dry_run: bool = False) -> dict:
    """Recycle leftover folders, but only those ``find_leftovers`` reports."""
    report = find_leftovers(app_name, install_location, publisher)
    if report["still_installed"]:
        return {
            "dry_run": dry_run, "deleted_count": 0, "paths": [], "bytes": 0,
            "skipped": [], "errors": [
                f'"{app_name}" is still installed. Finish its uninstaller, then scan for leftovers again.'
            ],
        }
    allowed = {f["path"] for f in report["leftover_files"]}
    result = trash_paths(
        paths,
        dry_run=dry_run,
        check=lambda p: None if p in allowed else "not a detected leftover of this app",
    )
    return {
        "dry_run": dry_run,
        "deleted_count": result["count"],
        "paths": result["paths"],
        "bytes": result["bytes"],
        "skipped": result["skipped"],
        "errors": result["errors"],
    }
