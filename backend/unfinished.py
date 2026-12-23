"""
Work that was cut off.

Everything that changes files keeps a small note on disk while it runs: what it
is doing, and the name of the half-written copy it is making, if any. The note
goes away when the work ends. If Adukku is closed, crashes or is restarted in
the middle, the note is still there the next time, so the person can be told
exactly what was interrupted, and the half-written copy can be removed. The
originals are never touched here.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

import database
import fs_safe

log = logging.getLogger("storageSense.unfinished")

# Only ever remove copies with one of Adukku's own endings.
PART_ENDINGS = (".adukku-part", ".wss-part")

_lock = threading.Lock()
_found: dict[str, dict] = {}        # cut-off work from an earlier run, until the person closes the message


def folder() -> Path:
    return Path(database.DB_PATH).parent / "unfinished"


class Note:
    """One piece of work in progress. Never raises: a note must not stop the work itself."""

    def __init__(self, label: str, **facts):
        self._lock = threading.Lock()
        self._file = None
        self.path = folder() / f"{int(time.time())}-{uuid.uuid4().hex[:8]}.jsonl"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self.path, "a", encoding="utf-8")
        except OSError:
            log.warning("could not keep a note of %s", label)
        self._write({"label": label, "started": time.time(), **facts})

    def _write(self, line: dict) -> None:
        with self._lock:
            if self._file is None:
                return
            try:
                self._file.write(json.dumps(line) + "\n")
                self._file.flush()          # handed to Windows: survives this process being ended
            except (OSError, ValueError):
                pass

    def part(self, path: str) -> None:
        """A half-written copy with this name exists from now on."""
        self._write({"part": path})

    def expect(self, total: int) -> None:
        self._write({"total": total})

    def item(self) -> None:
        """One more item is completely done."""
        self._write({"done": 1})

    def close(self) -> None:
        with self._lock:
            if self._file is None:
                return
            try:
                self._file.close()
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            self._file = None


def _read(path: Path) -> Optional[dict]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    out: dict = {"done": 0, "parts": []}
    for raw in lines:
        try:
            line = json.loads(raw)
        except ValueError:
            continue                        # the last line may be cut off too
        if "part" in line:
            out["parts"].append(line["part"])
        elif line.get("done"):
            out["done"] += 1
        else:
            out.update({k: v for k, v in line.items() if k not in ("done", "parts")})
    return out if out.get("label") else None


def remove_part(path: str) -> bool:
    """Remove one half-written copy. True when none is left."""
    if not path.endswith(PART_ENDINGS) or not os.path.isabs(path):
        return True
    try:
        if fs_safe.is_link(path) or os.path.isfile(path):
            fs_safe.remove_file(path)
        elif os.path.isdir(path):
            fs_safe.remove_verified_tree(path)
    except OSError:
        pass
    return not os.path.lexists(path)        # the journals clean up as well, so it may have gone meanwhile


def _describe(info: dict) -> str:
    total, done = info.get("total"), info["done"]
    what = f"Adukku stopped in the middle of this: {info['label']}."
    if total == 1:
        what += " It was not finished." if not done else ""
    elif total:
        what += (f" {done} of {total} {'was' if done == 1 else 'were'} finished."
                 if done else f" None of the {total} were finished.")
    elif done:
        what += f" {done} {'was' if done == 1 else 'were'} finished."
    return what + " " + (info.get("safe") or "Please check before you do it again.")


def recover() -> None:
    """Called once when the backend starts: find work that was cut off last time."""
    try:
        left = sorted(folder().glob("*.jsonl"))
    except OSError:
        return
    for path in left:
        info = _read(path)
        if info is None:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        with _lock:
            _found[path.stem] = {"id": path.stem, "label": info["label"], "started": info.get("started"),
                                 "message": _describe(info), "leftover": None, "_file": path}
        # On its own thread: the drive these are on may be the one that got stuck.
        threading.Thread(target=_clear_parts, args=(path.stem, info["parts"]), daemon=True).start()


def _clear_parts(key: str, parts: list[str]) -> None:
    left = [p for p in dict.fromkeys(parts) if not remove_part(p)]
    with _lock:
        if key in _found and left:
            _found[key]["leftover"] = left[0]


def found() -> list[dict]:
    with _lock:
        return [{k: v for k, v in f.items() if not k.startswith("_")} for f in _found.values()]


def dismiss(key: str) -> bool:
    with _lock:
        entry = _found.pop(key, None)
    if entry is None:
        return False
    try:
        entry["_file"].unlink(missing_ok=True)
    except OSError:
        pass
    return True
