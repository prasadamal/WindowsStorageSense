"""
Small bridges to the Windows shell, through PowerShell (no extra native code):

* the Windows clipboard for files, so Copy in File Explorer then Paste in
  Adukku works, and the other way round (including Cut);
* the shell's own actions for a file ("Open with", "Edit", "Print", "Scan with
  Defender", "Add to archive" and other apps' entries), so they can be shown
  under "More Windows options".

Paths are handed to PowerShell as JSON in an environment variable, never
pasted into the script, so a file name cannot inject commands.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Optional

IS_WINDOWS = os.name == "nt"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_BASE = ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass", "-Command"]

_READ_CLIPBOARD = r"""
Add-Type -AssemblyName System.Windows.Forms
$d = [System.Windows.Forms.Clipboard]::GetDataObject()
$out = @{ paths = @(); mode = 'copy' }
if ($d -and $d.GetDataPresent([System.Windows.Forms.DataFormats]::FileDrop)) {
  $out.paths = @($d.GetData([System.Windows.Forms.DataFormats]::FileDrop))
  $eff = $d.GetData('Preferred DropEffect')
  if ($eff) { $b = New-Object byte[] 4; [void]$eff.Read($b, 0, 4); if (($b[0] -band 2) -ne 0) { $out.mode = 'cut' } }
}
$out | ConvertTo-Json -Compress
"""

_WRITE_CLIPBOARD = r"""
Add-Type -AssemblyName System.Windows.Forms
$a = $env:ADUKKU_ARGS | ConvertFrom-Json
if (@($a.paths).Count -eq 0) { [System.Windows.Forms.Clipboard]::Clear(); 'ok'; exit 0 }
$list = New-Object System.Collections.Specialized.StringCollection
foreach ($p in $a.paths) { [void]$list.Add($p) }
$data = New-Object System.Windows.Forms.DataObject
$data.SetFileDropList($list)
$effect = if ($a.mode -eq 'cut') { 2 } else { 5 }
$data.SetData('Preferred DropEffect', (New-Object System.IO.MemoryStream(,[byte[]]($effect,0,0,0))))
[System.Windows.Forms.Clipboard]::SetDataObject($data, $true)
'ok'
"""

_LIST_VERBS = r"""
$a = $env:ADUKKU_ARGS | ConvertFrom-Json
$sh = New-Object -ComObject Shell.Application
$p = $a.path.TrimEnd('\')
if ($p.Length -le 2) { $item = $sh.Namespace($p + '\').Self }
else { $item = $sh.Namespace((Split-Path $p -Parent)).ParseName((Split-Path $p -Leaf)) }
$names = @()
if ($item) { foreach ($v in $item.Verbs()) { if ($v.Name) { $names += $v.Name } } }
ConvertTo-Json -Compress @($names)
"""

# Runs detached; stays alive while a window it opened (Properties, a dialog)
# is still open, because closing the host process would close that window.
_RUN_VERB = r"""
$a = $env:ADUKKU_ARGS | ConvertFrom-Json
$sh = New-Object -ComObject Shell.Application
$p = $a.path.TrimEnd('\')
if ($p.Length -le 2) { $item = $sh.Namespace($p + '\').Self }
else { $item = $sh.Namespace((Split-Path $p -Parent)).ParseName((Split-Path $p -Leaf)) }
foreach ($v in $item.Verbs()) { if ($v.Name -eq $a.verb) { $v.DoIt(); break } }
Start-Sleep -Seconds 3
$until = (Get-Date).AddHours(1)
while ((Get-Date) -lt $until) {
  $w = (Get-Process -Id $PID).MainWindowHandle
  if ($w -eq 0) { break }
  Start-Sleep -Seconds 1
}
"""

# Actions Adukku already does itself, with its own safety checks.
HIDDEN_VERBS = {"cut", "copy", "delete", "rename", "paste", "create shortcut", "open", "open in new window",
                "pin to quick access", "unpin from quick access"}


def _run(script: str, payload: Optional[dict] = None, timeout: float = 15) -> str:
    env = dict(os.environ)
    if payload is not None:
        env["ADUKKU_ARGS"] = json.dumps(payload)
    out = subprocess.run(_BASE + [script], capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=timeout, env=env, creationflags=_NO_WINDOW)
    if out.returncode != 0:
        lines = [l.strip() for l in (out.stderr or "").splitlines() if l.strip()]
        raise OSError((lines[0] if lines else f"PowerShell exited with {out.returncode}")[:300])
    return out.stdout.strip()


def read_clipboard() -> dict:
    if not IS_WINDOWS:
        return {"paths": [], "mode": "copy", "supported": False}
    data = json.loads(_run(_READ_CLIPBOARD) or "{}")
    paths = data.get("paths") or []
    if isinstance(paths, str):
        paths = [paths]
    return {"paths": [p for p in paths if p], "mode": data.get("mode", "copy"), "supported": True}


def write_clipboard(paths: list[str], mode: str) -> dict:
    if mode not in ("copy", "cut"):
        raise ValueError("mode must be copy or cut")
    if not IS_WINDOWS:
        return {"ok": False, "supported": False}
    _run(_WRITE_CLIPBOARD, {"paths": [p for p in paths if p][:5000], "mode": mode})
    return {"ok": True, "supported": True}


def clean_verb(name: str) -> str:
    """'&Open with...' -> 'Open with…' for display."""
    label = re.sub(r"&(?!&)", "", name).replace("&&", "&").strip()
    return label[:-3] + "…" if label.endswith("...") else label


def list_verbs(path: str) -> list[dict]:
    if not IS_WINDOWS or not os.path.lexists(path):
        return []
    raw = json.loads(_run(_LIST_VERBS, {"path": path}) or "[]")
    if isinstance(raw, str):
        raw = [raw]
    verbs, seen = [], set()
    for name in raw:
        label = clean_verb(name)
        key = label.lower().rstrip("…")
        if not label or key in HIDDEN_VERBS or key in seen:
            continue
        seen.add(key)
        verbs.append({"verb": name, "label": label})
    return verbs


def run_verb(path: str, verb: str) -> dict:
    if not IS_WINDOWS:
        return {"started": False, "supported": False}
    if not os.path.lexists(path):
        raise FileNotFoundError(path)
    allowed = {v["verb"] for v in list_verbs(path)}
    if verb not in allowed:
        raise PermissionError("That action is not offered for this item")
    env = dict(os.environ, ADUKKU_ARGS=json.dumps({"path": path, "verb": verb}))
    subprocess.Popen(_BASE + [_RUN_VERB], env=env, creationflags=_NO_WINDOW,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"started": True, "supported": True}


def show_properties(path: str) -> dict:
    """The Windows Properties window (security, previous versions, details)."""
    if not IS_WINDOWS:
        return {"started": False, "supported": False}
    for v in json.loads(_run(_LIST_VERBS, {"path": path}) or "[]"):
        if clean_verb(v).lower() == "properties":
            env = dict(os.environ, ADUKKU_ARGS=json.dumps({"path": path, "verb": v}))
            subprocess.Popen(_BASE + [_RUN_VERB], env=env, creationflags=_NO_WINDOW,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"started": True, "supported": True}
    return {"started": False, "supported": True}
