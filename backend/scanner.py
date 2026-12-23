"""
Disk scanner.

Scans drives recursively in a background thread and writes results to
SQLite; the API layer polls ``get_scan_status`` for progress.

Safety rules enforced:
  • Blocked paths are skipped.
  • Symlinks are flagged and not followed recursively.
  • Long paths use the \\?\\ prefix.
  • Scans run in a background thread; the API stays responsive.
"""

import json
import os
import stat
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import psutil

import drives as drive_check
import work
from database import get_connection
from safety import enforce_extended_path, is_protected_tree

_running: dict[int, work.Work] = {}       # session id -> its scan
_running_lock = threading.Lock()

# Scan sessions to keep. Every full scan stores one row per file, so old
# sessions are pruned or the database grows by hundreds of MB per scan.
KEEP_SESSIONS = 2

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _is_link_or_junction(path: str) -> bool:
    """os.walk on Python 3.11 follows NTFS junctions; treat them like symlinks."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


# ---------------------------------------------------------------------------
# Drive helpers
# ---------------------------------------------------------------------------

_last_seen: dict[str, dict] = {}         # what each drive said the last time it answered
_last_partitions: list = []


def _partitions() -> list:
    """The mounted drives. Windows asks each one for its name here, so a stuck one can hold it up."""
    global _last_partitions
    found = drive_check.each([None], lambda _: psutil.disk_partitions(all=False))[0]
    if found is not None:
        _last_partitions = found
    return _last_partitions


def list_drives() -> list[dict]:
    """Return info for every mounted drive visible to psutil.

    A drive that does not answer is listed with ``not_answering`` and what was
    last known about it, instead of keeping everyone waiting for it."""
    parts = _partitions()
    answering = drive_check.each(parts, lambda p: drive_check.answers(drive_check.volume_of(p.mountpoint)),
                                 wait=drive_check.SLOW_AFTER + 1)
    drives = []
    for part, ok in zip(parts, answering):
        if not ok:
            blank = {"path": part.mountpoint, "device": part.device, "fstype": part.fstype, "total_bytes": 0,
                     "used_bytes": 0, "free_bytes": 0, "percent_used": 0, "drive_type": "Unknown",
                     "label": part.mountpoint}
            drives.append({**blank, **_last_seen.get(part.mountpoint, {}), "not_answering": True})
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
            drives.append(
                {
                    "path": part.mountpoint,
                    "device": part.device,
                    "fstype": part.fstype,
                    "total_bytes": usage.total,
                    "used_bytes": usage.used,
                    "free_bytes": usage.free,
                    "percent_used": usage.percent,
                    "drive_type": _detect_drive_type(part.mountpoint),
                    "label": _get_volume_label(part.mountpoint),
                }
            )
            _last_seen[part.mountpoint] = drives[-1]
        except (PermissionError, OSError):
            continue
    return drives


_drive_types: dict[str, str] = {}
_types_asked: Optional[drive_check.Asked] = None


def _detect_drive_type(mountpoint: str) -> str:
    """Detect whether a drive is SSD, HDD, Removable, Network, or Unknown.

    Windows' management service (WMI) can take seconds or hang, so it is asked
    once per drive letter, on its own thread, and waited for only briefly."""
    global _types_asked
    letter = mountpoint.rstrip("\\").rstrip("/")
    if letter not in _drive_types:
        if _types_asked is None or _types_asked.done:
            _types_asked = drive_check.Asked(_ask_drive_types)
        _types_asked.wait(2.0)
        if _types_asked.done:
            _drive_types.setdefault(letter, "Unknown")
    return _drive_types.get(letter, "Unknown")


def _ask_drive_types() -> None:
    import pythoncom  # Windows only
    import wmi
    pythoncom.CoInitialize()
    try:
        for disk in wmi.WMI().Win32_DiskDrive():
            media, model = getattr(disk, "MediaType", "") or "", disk.Model or ""
            kind = "SSD" if "SSD" in media.upper() or "SSD" in model.upper() else "HDD" if "Fixed" in media else None
            for partition in disk.associators("Win32_DiskDriveToDiskPartition"):
                for logical in partition.associators("Win32_LogicalDiskToPartition"):
                    if kind:
                        _drive_types[logical.DeviceID.rstrip("\\")] = kind
    finally:
        pythoncom.CoUninitialize()


def _get_volume_label(mountpoint: str) -> str:
    try:
        import ctypes
        label = ctypes.create_unicode_buffer(256)
        ctypes.windll.kernel32.GetVolumeInformationW(
            mountpoint, label, 256, None, None, None, None, 0
        )
        return label.value or mountpoint
    except Exception:
        return mountpoint


# ---------------------------------------------------------------------------
# File categorisation (inline — also used by categorizer module)
# ---------------------------------------------------------------------------

CATEGORY_MAP: dict[str, str] = {
    # Movies / Video
    ".mp4": "Movies", ".mkv": "Movies", ".avi": "Movies", ".mov": "Movies",
    ".wmv": "Movies", ".flv": "Movies", ".m4v": "Movies", ".ts": "Movies",
    ".webm": "Movies", ".vob": "Movies",
    # Documents
    ".pdf": "Documents", ".doc": "Documents", ".docx": "Documents",
    ".xls": "Documents", ".xlsx": "Documents", ".ppt": "Documents",
    ".pptx": "Documents", ".txt": "Documents", ".odt": "Documents",
    ".csv": "Documents", ".rtf": "Documents", ".md": "Documents",
    # Images
    ".jpg": "Images", ".jpeg": "Images", ".png": "Images", ".gif": "Images",
    ".bmp": "Images", ".tiff": "Images", ".tif": "Images", ".svg": "Images",
    ".heic": "Images", ".webp": "Images", ".raw": "Images", ".cr2": "Images",
    ".nef": "Images",
    # Music
    ".mp3": "Music", ".flac": "Music", ".aac": "Music", ".wav": "Music",
    ".ogg": "Music", ".wma": "Music", ".m4a": "Music", ".opus": "Music",
    # Archives
    ".zip": "Archives", ".rar": "Archives", ".7z": "Archives",
    ".tar": "Archives", ".gz": "Archives", ".bz2": "Archives",
    ".xz": "Archives", ".iso": "Archives",
    # Applications
    ".exe": "Applications", ".msi": "Applications", ".dll": "Applications",
    ".apk": "Applications",
    # Games (common package extensions)
    ".vpk": "Games",
}


def categorise_file(path: str) -> str:
    ext = Path(path).suffix.lower()
    return CATEGORY_MAP.get(ext, "Other")


# ---------------------------------------------------------------------------
# Core scan routine (runs in thread pool)
# ---------------------------------------------------------------------------

def _scan_drive_sync(
    drive_path: str,
    session_id: int,
    progress_list: list,
) -> int:
    """Blocking scan of a single drive. Called from thread pool."""
    conn = get_connection()
    file_count = 0
    batch: list[tuple] = []
    BATCH_SIZE = 500

    def flush():
        nonlocal batch
        conn.executemany(
            """
            INSERT OR IGNORE INTO files
                (session_id, path, name, extension, size_bytes, category,
                 last_accessed, last_modified, created_at_ts, is_symlink, drive_path)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """,
            batch,
        )
        conn.commit()
        batch = []

    try:
        for root, dirs, files in work.walk(drive_path, topdown=True, followlinks=False):
            # Skip system areas, symlinks and junctions
            dirs[:] = [
                d for d in dirs
                if not is_protected_tree(os.path.join(root, d))
                and not _is_link_or_junction(os.path.join(root, d))
            ]

            for fname in files:
                raw_path = os.path.join(root, fname)
                fpath = enforce_extended_path(raw_path)
                try:
                    st = os.lstat(fpath)
                    is_sym = stat.S_ISLNK(st.st_mode)
                    size = st.st_size
                    ext = Path(fname).suffix.lower()
                    cat = CATEGORY_MAP.get(ext, "Other")
                    atime = datetime.fromtimestamp(st.st_atime, tz=timezone.utc).isoformat()
                    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
                    ctime = datetime.fromtimestamp(st.st_ctime, tz=timezone.utc).isoformat()

                    batch.append(
                        (
                            session_id, raw_path, fname, ext, size, cat,
                            atime, mtime, ctime, int(is_sym), drive_path,
                        )
                    )
                    file_count += 1
                    if len(batch) >= BATCH_SIZE:
                        flush()
                        progress_list.append(file_count)
                except (PermissionError, OSError):
                    continue
        flush()
    finally:
        conn.close()

    return file_count


# ---------------------------------------------------------------------------
# Public API (synchronous; FastAPI runs callers in its threadpool)
# ---------------------------------------------------------------------------

def start_scan(drive_paths: list[str]) -> int:
    """Create a scan session and launch background scanning. Returns session_id."""
    there = drive_check.each(drive_paths, os.path.isdir)
    drive_paths = [d for d, ok in zip(drive_paths, there) if ok]
    conn = get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO scan_sessions(drive_paths, status) VALUES(?,?)",
            (json.dumps(drive_paths), "running"),
        )
        session_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    w = work.Work("Scanning", volumes=tuple(sorted({drive_check.volume_of(d) for d in drive_paths})))
    with _running_lock:
        _running[session_id] = w

    def run():
        try:
            with work.doing(w):
                w.thread_id = threading.get_native_id()
                _run_full_scan(session_id, drive_paths)
        except work.Stopped:
            pass
        finally:
            w.thread_ended = True
            w.settle()
            with _running_lock:
                _running.pop(session_id, None)
    # A thread per scan: one stuck on a dead drive must not use up a place that
    # every later scan would wait for.
    threading.Thread(target=run, name=f"scan-{session_id}", daemon=True).start()
    return session_id


def stop_scan(session_id: int) -> bool:
    """Stop a scan. What it found so far is dropped; the previous scan stays in use."""
    with _running_lock:
        w = _running.get(session_id)
    if w is None:
        return False
    _set_status(session_id, "stopped")      # at once, even when the scan is stuck on a drive
    w.stop()
    return True


def _set_status(session_id: int, status: str) -> None:
    conn = get_connection()
    try:
        conn.execute("UPDATE scan_sessions SET status=? WHERE id=? AND status='running'", (status, session_id))
        conn.commit()
    finally:
        conn.close()


def _silent_drives(session_id: int) -> list[str]:
    with _running_lock:
        w = _running.get(session_id)
    return w.silent_drives() if w else []


def _run_full_scan(session_id: int, drive_paths: list[str]) -> None:
    """Runs in a thread: scans all drives, marks the session complete, prunes old ones."""
    conn = get_connection()
    progress: list[int] = []
    try:
        for drive in drive_paths:
            _scan_drive_sync(drive, session_id, progress)
        conn.execute(
            "UPDATE scan_sessions SET status=?, finished_at=CURRENT_TIMESTAMP WHERE id=? AND status='running'",
            ("complete", session_id),
        )
        conn.commit()
    except Exception as exc:
        conn.execute(
            "UPDATE scan_sessions SET status=? WHERE id=?",
            (f"error: {exc}", session_id),
        )
        conn.commit()
        return
    finally:
        conn.close()
    try:
        prune_old_sessions(KEEP_SESSIONS)
    except Exception:
        pass


def mark_interrupted_sessions() -> None:
    """Sessions still marked running at startup were cut off by an app exit."""
    conn = get_connection()
    try:
        conn.execute("UPDATE scan_sessions SET status='interrupted' WHERE status='running'")
        conn.commit()
    finally:
        conn.close()


def prune_old_sessions(keep: int = KEEP_SESSIONS) -> int:
    """Delete all but the newest *keep* completed sessions (and failed ones). Returns count removed."""
    conn = get_connection()
    try:
        keep_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM scan_sessions WHERE status='complete' ORDER BY id DESC LIMIT ?",
            (keep,),
        ).fetchall()]
        running_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM scan_sessions WHERE status='running'"
        ).fetchall()]
        protect = set(keep_ids) | set(running_ids)
        old_ids = [r["id"] for r in conn.execute("SELECT id FROM scan_sessions").fetchall()
                   if r["id"] not in protect]
        for sid in old_ids:
            conn.execute(
                "DELETE FROM duplicate_files WHERE group_id IN "
                "(SELECT id FROM duplicate_groups WHERE session_id=?)", (sid,))
            conn.execute("DELETE FROM duplicate_groups WHERE session_id=?", (sid,))
            conn.execute("DELETE FROM junk_items WHERE session_id=?", (sid,))
            conn.execute("DELETE FROM files WHERE session_id=?", (sid,))
            conn.execute("DELETE FROM scan_sessions WHERE id=?", (sid,))
        conn.commit()
        return len(old_ids)
    finally:
        conn.close()


def get_scan_status(session_id: int) -> dict:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM scan_sessions WHERE id=?", (session_id,)
        ).fetchone()
        if not row:
            return {"status": "not_found"}
        count_row = conn.execute(
            "SELECT COUNT(*) as cnt FROM files WHERE session_id=?", (session_id,)
        ).fetchone()
        return {
            "session_id": row["id"],
            "status": row["status"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "files_found": count_row["cnt"] if count_row else 0,
            "silent_drives": _silent_drives(session_id) if row["status"] == "running" else [],
        }
    finally:
        conn.close()


def get_top_files(session_id: int, limit: int = 50) -> list[dict]:
    """Return the largest files from a completed scan."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT path, name, extension, size_bytes, category, last_accessed,
                   last_modified, drive_path, is_symlink
            FROM files
            WHERE session_id=? AND is_symlink=0
            ORDER BY size_bytes DESC
            LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_category_summary(session_id: int) -> list[dict]:
    """Return total size per file category."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT category,
                   COUNT(*) as file_count,
                   SUM(size_bytes) as total_bytes
            FROM files
            WHERE session_id=? AND is_symlink=0
            GROUP BY category
            ORDER BY total_bytes DESC
            """,
            (session_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_latest_session_id() -> Optional[int]:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id FROM scan_sessions WHERE status='complete' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["id"] if row else None
    finally:
        conn.close()
