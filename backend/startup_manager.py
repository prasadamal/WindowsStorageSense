r"""
Startup Manager: lists programs that start with Windows and lets the user
enable or disable them.

Sources:
  1. Registry Run keys (HKCU, HKLM, HKLM WOW6432Node), plus RunOnce (read-only)
  2. Startup folders (per user and all users)
  3. Task Scheduler tasks that trigger at logon (read-only)

Enable / disable uses the same mechanism as Task Manager and Windows
Settings: a flag under ...\Explorer\StartupApproved. The original Run entry is
never removed, so a change made here can be undone from Task Manager and
vice versa.

Version 3.0 of this app disabled items by moving them to a non-standard
``...\Run_disabled`` key. Those items are still listed (as disabled) and can
be re-enabled, which moves them back.
"""

from __future__ import annotations

import csv
import io
import os
import struct
import subprocess
import time
from typing import Optional

try:
    import winreg
    HAS_WINREG = True
except ImportError:
    winreg = None
    HAS_WINREG = False

from database import get_connection

RUN_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
RUN_WOW_KEY = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
RUN_ONCE_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce"
LEGACY_DISABLED_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run_disabled"
APPROVED_ROOT = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"

# StartupApproved values are 12 bytes: a flag DWORD then a FILETIME.
# Even flag (0x02, 0x06) = enabled, odd (0x03, 0x07) = disabled.
_ENABLED_BLOB = bytes([0x02]) + bytes(11)


def approved_blob(enabled: bool, now: Optional[float] = None) -> bytes:
    if enabled:
        return _ENABLED_BLOB
    now = time.time() if now is None else now
    filetime = int((now + 11644473600) * 10_000_000)
    return struct.pack("<IQ", 0x03, filetime)


def is_enabled_blob(data) -> bool:
    if not data:
        return True
    return (bytes(data)[0] & 0x01) == 0


def _hive(name: str):
    return winreg.HKEY_LOCAL_MACHINE if name == "HKLM" else winreg.HKEY_CURRENT_USER


def _locations() -> dict[str, dict]:
    """location id -> where items live and where their enabled flag lives."""
    appdata = os.environ.get("APPDATA", "")
    programdata = os.environ.get("ProgramData", r"C:\ProgramData")
    return {
        "HKCU": {"kind": "registry", "hive": "HKCU", "key": RUN_KEY, "approved": "Run"},
        "HKLM": {"kind": "registry", "hive": "HKLM", "key": RUN_KEY, "approved": "Run"},
        "HKLM_WOW": {"kind": "registry", "hive": "HKLM", "key": RUN_WOW_KEY, "approved": "Run32"},
        "HKCU_LEGACY": {"kind": "legacy", "hive": "HKCU", "key": LEGACY_DISABLED_KEY, "restore": "HKCU"},
        "HKLM_LEGACY": {"kind": "legacy", "hive": "HKLM", "key": LEGACY_DISABLED_KEY, "restore": "HKLM"},
        "STARTUP_USER": {"kind": "folder", "hive": "HKCU", "approved": "StartupFolder",
                         "dir": os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")},
        "STARTUP_ALL": {"kind": "folder", "hive": "HKLM", "approved": "StartupFolder",
                        "dir": os.path.join(programdata, "Microsoft", "Windows", "Start Menu", "Programs", "StartUp")},
    }


def _impact_from_command(command: str) -> str:
    """Crude heuristic: known heavy apps -> High, helpers -> Low, else Medium."""
    heavy = ["teams", "onedrive", "skype", "discord", "slack", "zoom", "antivirus", "security"]
    low = ["update", "helper", "notify", "tray"]
    c = command.lower()
    if any(h in c for h in heavy):
        return "High"
    if any(l in c for l in low):
        return "Low"
    return "Medium"


def _read_values(hive_name: str, key_path: str) -> list[tuple[str, object]]:
    try:
        with winreg.OpenKey(_hive(hive_name), key_path, 0, winreg.KEY_READ) as key:
            out = []
            i = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                out.append((name, value))
                i += 1
            return out
    except OSError:
        return []


def _approved_state(hive_name: str, approved_subkey: str, name: str) -> bool:
    try:
        with winreg.OpenKey(_hive(hive_name), APPROVED_ROOT + "\\" + approved_subkey,
                            0, winreg.KEY_READ) as key:
            data, _ = winreg.QueryValueEx(key, name)
            return is_enabled_blob(data)
    except OSError:
        return True


def _item(name, command, source, location, source_path, enabled, toggleable=True, impact=None):
    return {
        "name": name,
        "command": str(command),
        "source": source,
        "location": location,
        "source_path": source_path,
        "enabled": enabled,
        "toggleable": toggleable,
        "needs_admin": location.startswith("HKLM") or location == "STARTUP_ALL",
        "impact": impact or _impact_from_command(str(command)),
    }


def _registry_items() -> list[dict]:
    items = []
    for loc_id, loc in _locations().items():
        if loc["kind"] == "registry":
            for name, value in _read_values(loc["hive"], loc["key"]):
                enabled = _approved_state(loc["hive"], loc["approved"], name)
                items.append(_item(name, value, "registry", loc_id,
                                   f"{loc['hive']}\\{loc['key']}", enabled))
        elif loc["kind"] == "legacy":
            for name, value in _read_values(loc["hive"], loc["key"]):
                items.append(_item(name, value, "registry", loc_id,
                                   f"{loc['hive']}\\{loc['key']}", False))
    for name, value in _read_values("HKCU", RUN_ONCE_KEY):
        items.append(_item(name, value, "registry", "HKCU_RUNONCE",
                           f"HKCU\\{RUN_ONCE_KEY}", True, toggleable=False))
    return items


def _startup_folder_items() -> list[dict]:
    items = []
    for loc_id, loc in _locations().items():
        if loc["kind"] != "folder" or not os.path.isdir(loc["dir"]):
            continue
        try:
            entries = list(os.scandir(loc["dir"]))
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file() or entry.name.lower() == "desktop.ini":
                continue
            enabled = _approved_state(loc["hive"], loc["approved"], entry.name) if HAS_WINREG else True
            items.append(_item(entry.name, entry.path, "startup_folder", loc_id,
                               loc["dir"], enabled, impact="Medium"))
    return items


def parse_schtasks_csv(output: str) -> list[dict]:
    """Parse ``schtasks /Query /FO CSV /V`` output into logon-triggered tasks."""
    items: list[dict] = []
    seen: set[str] = set()
    header: Optional[list[str]] = None
    for row in csv.reader(io.StringIO(output)):
        if not row:
            continue
        if row[0] == "HostName":
            header = row
            continue
        if header is None or len(row) != len(header):
            continue
        rec = dict(zip(header, row))
        task = rec.get("TaskName", "")
        schedule = (rec.get("Schedule Type", "") + " " + rec.get("Schedule", "")).lower()
        if "logon" not in schedule and "log on" not in schedule:
            continue
        if not task or task in seen or task.lower().startswith("\\microsoft\\"):
            continue
        seen.add(task)
        state = rec.get("Scheduled Task State", "Enabled").strip().lower()
        items.append(_item(task.rsplit("\\", 1)[-1], rec.get("Task To Run", ""),
                           "task_scheduler", "TASK", task, state != "disabled",
                           toggleable=False, impact="Medium"))
    return items


def _scheduled_task_items() -> list[dict]:
    try:
        result = subprocess.run(
            ["schtasks", "/Query", "/FO", "CSV", "/V"],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return []
    return parse_schtasks_csv(result.stdout)


def list_startup_items() -> list[dict]:
    """Collect startup items from all sources."""
    if not HAS_WINREG:
        raise RuntimeError("The startup manager is only available on Windows")
    items = _registry_items() + _startup_folder_items() + _scheduled_task_items()

    conn = get_connection()
    try:
        conn.execute("DELETE FROM startup_items")
        conn.executemany(
            "INSERT INTO startup_items(name, command, source, source_path, enabled, impact) "
            "VALUES(?,?,?,?,?,?)",
            [(i["name"], i["command"], i["source"], i["source_path"],
              1 if i["enabled"] else 0, i["impact"]) for i in items],
        )
        conn.commit()
    finally:
        conn.close()
    return items


def _location_from_source_path(source_path: str) -> Optional[str]:
    """Best-effort mapping for clients that only send the old source_path."""
    sp = source_path.upper()
    if "RUN_DISABLED" in sp:
        return "HKLM_LEGACY" if sp.startswith("HKLM") else "HKCU_LEGACY"
    if "WOW6432NODE" in sp:
        return "HKLM_WOW"
    if sp.startswith("HKLM"):
        return "HKLM"
    if sp.startswith("HKCU"):
        return "HKCU"
    return None


def _set_approved(hive_name: str, approved_subkey: str, name: str, enabled: bool) -> None:
    with winreg.CreateKeyEx(_hive(hive_name), APPROVED_ROOT + "\\" + approved_subkey,
                            0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_BINARY, approved_blob(enabled))


def toggle_startup_item(name: str, location: Optional[str], enabled: bool,
                        source_path: str = "") -> dict:
    """Enable or disable a startup item."""
    if not HAS_WINREG:
        return {"success": False, "error": "The startup manager is only available on Windows"}
    loc_id = location or _location_from_source_path(source_path)
    loc = _locations().get(loc_id or "")
    if loc is None:
        return {"success": False, "error": "This kind of startup item cannot be changed here"}
    try:
        if loc["kind"] in ("registry", "folder"):
            _set_approved(loc["hive"], loc["approved"], name, enabled)
        elif loc["kind"] == "legacy":
            if not enabled:
                return {"success": True}  # already disabled
            # Move the value back from Run_disabled to Run and mark it enabled.
            target = _locations()[loc["restore"]]
            with winreg.OpenKey(_hive(loc["hive"]), loc["key"], 0,
                                winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                value, vtype = winreg.QueryValueEx(key, name)
                with winreg.CreateKeyEx(_hive(target["hive"]), target["key"], 0,
                                        winreg.KEY_SET_VALUE) as run:
                    winreg.SetValueEx(run, name, 0, vtype, value)
                winreg.DeleteValue(key, name)
            _set_approved(target["hive"], target["approved"], name, True)
        return {"success": True}
    except PermissionError:
        return {"success": False, "error": "Administrator rights are needed to change this item"}
    except OSError as e:
        return {"success": False, "error": str(e)}
