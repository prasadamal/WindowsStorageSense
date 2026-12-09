"""
The background indexing job.

One run:

1. **Scanning**: walk the chosen folders (skipping protected, hidden, app,
   package and secret locations) and list candidate files.
2. **Reading**: for each new or changed file (size or date differs, then the
   content hash confirms), extract text, split it into passages, compute their
   meaning vectors and store everything. Unchanged files are skipped.
3. **Meaning**: fill in vectors for passages that do not have one yet (for
   example after the meaning model became available).
4. **Cleanup**: forget files that were deleted, moved away or excluded.

The job runs in its own thread at low priority, sleeps a little between files,
can be paused, resumed and cancelled, and pauses itself while Windows battery
saver is on. It only ever reads user files.
"""

from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import hashlib
import logging
import os
import sys
import threading
import time
from pathlib import Path
import private_area
from typing import Optional

from file_kinds import kind_of

from . import chunking, collections as colls, dates as dates_mod, embedder as emb_mod, extractors, ocr, rules
from .query_parser import KIND_EXTS
from .store import Store

log = logging.getLogger("storageSense.search")

DEFAULT_SETTINGS = {
    "enabled": False,            # nothing is indexed until the user starts it
    "folders": None,             # None = the default library folders
    "excluded": [],
    "max_file_mb": 50,
    "ocr_enabled": False,
    "semantic_enabled": True,
    "schedule_hours": 6,
    "throttle_ms": 2,
    "extract_timeout_s": 30,
    "pause_on_battery_saver": True,
}
# OneDrive / cloud "online-only" files: opening one downloads it.
_CLOUD_ONLY_ATTRS = 0x00001000 | 0x00040000 | 0x00400000   # OFFLINE | RECALL_ON_OPEN | RECALL_ON_DATA_ACCESS


def is_cloud_only(st) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & _CLOUD_ONLY_ATTRS)


_EXT_KIND = {ext: kind for kind, exts in KIND_EXTS.items() for ext in exts}


def file_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return _EXT_KIND.get(ext) or kind_of(path)


def hash_file(path: str, limit: Optional[int] = None) -> str:
    h = hashlib.blake2b(digest_size=16)
    read = 0
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
            read += len(block)
            if limit and read >= limit:
                break
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Windows: low priority and battery saver
# ---------------------------------------------------------------------------

def lower_thread_priority() -> None:
    """Background mode: lower CPU *and* disk priority for this thread (Windows)."""
    if sys.platform != "win32":
        return
    try:
        k32 = ctypes.windll.kernel32
        THREAD_MODE_BACKGROUND_BEGIN, THREAD_PRIORITY_BELOW_NORMAL = 0x00010000, -1
        if not k32.SetThreadPriority(k32.GetCurrentThread(), THREAD_MODE_BACKGROUND_BEGIN):
            k32.SetThreadPriority(k32.GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL)
    except Exception:
        pass


class _ProcessPriority:
    """BELOW_NORMAL for the whole backend while a run is busy (covers ONNX Runtime's threads)."""

    def __enter__(self):
        self.old = None
        try:
            import psutil
            p = psutil.Process()
            self.old = p.nice()
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 10)
        except Exception:
            self.old = None
        return self

    def __exit__(self, *exc):
        if self.old is not None:
            try:
                import psutil
                psutil.Process().nice(self.old)
            except Exception:
                pass


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def battery_saver_on() -> bool:
    if sys.platform != "win32":
        return False
    try:
        st = _SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            return st.SystemStatusFlag == 1
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# The service: settings + one job at a time
# ---------------------------------------------------------------------------

class SearchService:
    def __init__(self, db_path: Path):
        self.store = Store(db_path)
        self._thread: Optional[threading.Thread] = None
        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self.state = self._idle_state()
        self.state.update(self.store.get_meta("last_run") or {})
        self.state["state"] = "idle"

    # -- settings --------------------------------------------------------------

    def settings(self) -> dict:
        s = dict(DEFAULT_SETTINGS)
        s.update(self.store.get_meta("settings") or {})
        if s["folders"] is None:
            s["folders"] = rules.default_folders()
        return s

    def update_settings(self, changes: dict) -> dict:
        current = dict(DEFAULT_SETTINGS)
        current.update(self.store.get_meta("settings") or {})
        if current["folders"] is None:
            current["folders"] = rules.default_folders()
        for key, value in changes.items():
            if key in DEFAULT_SETTINGS and value is not None:
                current[key] = value
        current["max_file_mb"] = max(1, min(2048, int(current["max_file_mb"])))
        current["schedule_hours"] = max(0, min(24 * 7, int(current["schedule_hours"])))
        self.store.set_meta("settings", current)
        return self.settings()

    def set_folders(self, folders: list[str]) -> dict:
        """Replace the folder list. Returns accepted folders and refusals."""
        accepted, refused = [], []
        for f in folders:
            f = os.path.normpath(f) if f else f
            problem = rules.root_problem(f)
            if problem is None and not os.path.isdir(f):
                problem = "folder not found"
            if problem:
                refused.append({"path": f, "reason": problem})
            elif f not in accepted:
                accepted.append(f)
        old = self.settings()["folders"]
        self.update_settings({"folders": accepted})
        for gone in set(old) - set(accepted):
            self.store.remove_paths_under(gone)
        self.store.bump_version()
        return {"folders": accepted, "refused": refused}

    def exclude(self, paths: list[str]) -> list[str]:
        excluded = list(dict.fromkeys(self.settings()["excluded"] + [os.path.normpath(p) for p in paths if p]))
        self.update_settings({"excluded": excluded})
        for p in paths:
            self.store.remove_paths_under(os.path.normpath(p))
        self.store.bump_version()
        return excluded

    # -- job control -------------------------------------------------------------

    @staticmethod
    def _idle_state() -> dict:
        return {"state": "idle", "phase": None, "done": 0, "total": 0, "current": None,
                "added": 0, "updated": 0, "unchanged": 0, "removed": 0, "failed": 0,
                "started_at": None, "finished_at": None, "paused_reason": None, "error": None}

    def status(self) -> dict:
        out = dict(self.state)
        out["running"] = self.running
        out["stats"] = self.store.stats()
        out["ocr"] = ocr.status()
        out["meaning"] = emb_mod.embedder_status() if self.settings()["semantic_enabled"] else \
            {"available": False, "reason": "Meaning search is turned off in settings.", "model": None}
        return out

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, full: bool = False) -> dict:
        with self._lock:
            if self.running:
                return {"started": False, "reason": "already running"}
            if not self.settings()["folders"]:
                return {"started": False, "reason": "no folders chosen"}
            self.update_settings({"enabled": True})
            self._pause.clear()
            self._cancel.clear()
            self.state = self._idle_state()
            self.state.update(state="running", phase="scanning", started_at=time.time())
            self._thread = threading.Thread(target=self._run, args=(full,), name="content-index", daemon=True)
            self._thread.start()
            return {"started": True}

    def pause(self, reason: str = "paused") -> None:
        if self.running:
            self._pause.set()
            self.state.update(state="paused", paused_reason=reason)

    def resume(self) -> None:
        if self.running:
            self._pause.clear()
            self.state.update(state="running", paused_reason=None)

    def cancel(self) -> None:
        self._cancel.set()
        self._pause.clear()

    def wait(self, timeout: Optional[float] = None) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)

    def wipe(self) -> None:
        """Delete everything the index stored; settings (folders) are kept, indexing turned off."""
        self.cancel()
        self.wait(30)
        settings = self.store.get_meta("settings") or {}
        settings["enabled"] = False
        db_path = self.store.path
        self.store.close_all()
        from .store import delete_index_files
        delete_index_files(db_path)
        self.store = Store(db_path)
        self.store.set_meta("settings", settings)
        self.state = self._idle_state()

    def scheduled_run(self) -> None:
        s = self.settings()
        if s["enabled"] and not self.running and s["schedule_hours"]:
            self.start()

    # -- the run ---------------------------------------------------------------

    def _checkpoint(self, settings: dict) -> bool:
        """Between files: honour pause/cancel/battery saver. False = stop now."""
        if settings.get("pause_on_battery_saver") and battery_saver_on() and not self._pause.is_set():
            self.pause("battery saver is on")
            while battery_saver_on() and not self._cancel.is_set() and self.state["paused_reason"] == "battery saver is on":
                time.sleep(30)
            if self.state["paused_reason"] == "battery saver is on":
                self.resume()
        while self._pause.is_set() and not self._cancel.is_set():
            time.sleep(0.2)
        return not self._cancel.is_set()

    def _run(self, full: bool) -> None:
        lower_thread_priority()
        settings = self.settings()
        store = self.store
        run = int(store.get_meta("run", 0)) + 1
        store.set_meta("run", run)
        try:
            with _ProcessPriority():
                self._do_run(settings, run, full)
        except Exception as exc:  # report, never crash the backend
            log.exception("content index run failed")
            self.state.update(state="error", error=f"{exc.__class__.__name__}: {exc}")
        finally:
            self.state["finished_at"] = time.time()
            if self.state["state"] in ("running", "paused"):
                self.state["state"] = "done"
            self.state["phase"] = None
            self.state["current"] = None
            keep = {k: self.state[k] for k in ("state", "added", "updated", "unchanged", "removed",
                                                "failed", "started_at", "finished_at", "error", "total")}
            store.set_meta("last_run", keep)
            store.bump_version()
            store.close()

    def _do_run(self, settings: dict, run: int, full: bool) -> None:
        store = self.store
        excluded = settings["excluded"]
        max_bytes = int(settings["max_file_mb"]) * 1024 * 1024
        ocr_fn = ocr.get_ocr(settings["ocr_enabled"])
        embedder = emb_mod.get_embedder() if settings["semantic_enabled"] else None
        model_id = getattr(embedder, "model_id", None)
        if embedder is not None and store.get_meta("model_id") != model_id:
            store.clear_vectors()  # vectors from another model are not comparable
            store.set_meta("model_id", model_id)
        throttle = max(0, settings["throttle_ms"]) / 1000

        # 1. scanning
        candidates: list[tuple[str, int, float, bool]] = []
        for root in settings["folders"]:
            if rules.root_problem(root) or not os.path.isdir(root) or private_area.is_private(root):
                continue
            stack = [root]
            while stack:
                if self._cancel.is_set():
                    self.state["state"] = "cancelled"
                    return
                folder = stack.pop()
                try:
                    with os.scandir(folder) as it:
                        entries = list(it)
                except OSError:
                    continue
                for e in entries:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if not rules.skip_dir(e, excluded):
                                stack.append(e.path)
                        elif e.is_file(follow_symlinks=False) and rules.skip_file(e, excluded) is None:
                            st = e.stat(follow_symlinks=False)
                            candidates.append((e.path, st.st_size, st.st_mtime, is_cloud_only(st)))
                    except OSError:
                        continue
                self.state["total"] = len(candidates)
        self.state.update(phase="reading", total=len(candidates))

        # 2. reading
        for i, (path, size, mtime, cloud_only) in enumerate(candidates):
            if not self._checkpoint(settings):
                self.state["state"] = "cancelled"
                return
            self.state.update(done=i, current=path)
            try:
                self._index_one(path, size, mtime, run, full, max_bytes, ocr_fn, embedder, settings, cloud_only)
            except Exception as exc:  # one bad file never stops the run
                self.state["failed"] += 1
                log.warning("indexing %s failed: %s", path, exc)
                row = store.file_row(path)
                if row:
                    store.mark_seen(row["id"], run)
            if throttle:
                time.sleep(throttle)
        self.state["done"] = len(candidates)

        # 3. meaning vectors still missing
        if embedder is not None:
            self.state.update(phase="meaning", current=None)
            while True:
                ids = store.missing_vector_files(200)
                if not ids:
                    break
                for fid in ids:
                    if not self._checkpoint(settings):
                        self.state["state"] = "cancelled"
                        return
                    rows = store.conn.execute("SELECT id, text FROM chunks WHERE file_id=? ORDER BY ord",
                                              (fid,)).fetchall()
                    vecs = embedder.embed([r["text"] for r in rows], kind="passage")
                    store.add_vectors(fid, [r["id"] for r in rows], vecs)

        # 3b. smart collections, when the sorting rules are newer than the stored tags
        if store.get_meta("tagger_version") != colls.TAGGER_VERSION:
            self.state.update(phase="sorting", current=None)
            self._retag_all()

        # 4. cleanup
        self.state.update(phase="cleanup", current=None)
        self.state["removed"] = store.remove_unseen(run)

    def _tag(self, file_id: int, name: str, text: str, more_text: str = "") -> None:
        tags = colls.classify_document(name, text)
        self.store.set_tags(file_id, tags.collections, tags.sensitive)
        found = dates_mod.extract_dates((text + "\n" + more_text) if more_text else text)
        self.store.set_dates(file_id, [(datetime.combine(f.day, datetime.min.time(), timezone.utc).timestamp(), f.label)
                                       for f in found])

    def _retag_all(self) -> None:
        """Re-sort every file from its stored text (after the rules changed)."""
        store = self.store
        store.clear_tags()
        for row in store.conn.execute("SELECT id, name FROM files").fetchall():
            texts = [t[0] for t in store.conn.execute(
                "SELECT text FROM chunks WHERE file_id=? ORDER BY ord LIMIT 40", (row["id"],))]
            self._tag(row["id"], row["name"], "\n".join(texts[:8]), "\n".join(texts[8:]))
        store.set_meta("tagger_version", colls.TAGGER_VERSION)

    def _index_one(self, path, size, mtime, run, full, max_bytes, ocr_fn, embedder, settings,
                   cloud_only: bool = False) -> None:
        store = self.store
        row = store.file_row(path)
        name = os.path.basename(path)
        ext = os.path.splitext(name)[1].lower()
        kind = file_kind(path)
        readable = extractors.can_extract(path)
        retry_for_ocr = row is not None and ((row["status"] == "ocr_off" and ocr_fn is not None)
                                             or (row["status"] == "cloud_only" and not cloud_only))
        if row is not None and not full and not retry_for_ocr \
                and row["size"] == size and abs(row["mtime"] - mtime) < 1e-3:
            store.mark_seen(row["id"], run)
            self.state["unchanged"] += 1
            return

        common = dict(path=path, name=name, folder=os.path.dirname(path), ext=ext, kind=kind,
                      size=size, mtime=mtime, run=run)
        if cloud_only and readable:
            # Reading it would make OneDrive download it: list it by name only.
            fid = store.upsert_file(**common, hash=None, status="cloud_only", chunks=0, ocr=False,
                                    note="online-only file: not downloaded, found by name only")
            self._tag(fid, name, "")
            self.state["added" if row is None else "updated"] += 1
            return
        if not readable or size > max_bytes:
            fid = store.upsert_file(**common, hash=None, status="too_big" if readable else "name_only",
                                    note=f"larger than {settings['max_file_mb']} MB" if readable else "",
                                    chunks=0, ocr=False)
            self._tag(fid, name, "")
            self.state["added" if row is None else "updated"] += 1
            return

        digest = hash_file(path)
        if row is not None and not full and not retry_for_ocr and row["hash"] == digest:
            store.touch(row["id"], size, mtime, run)   # only the date changed
            self.state["unchanged"] += 1
            return

        result = extractors.extract(path, timeout=float(settings["extract_timeout_s"]), ocr=ocr_fn)
        if result.status == "ocr_off" and settings["ocr_enabled"]:
            result.status, result.note = "ocr_unavailable", ocr.status()["reason"]
        passages = chunking.chunk_segments(result.segments)
        vectors = None
        if embedder is not None and passages:
            vectors = embedder.embed([p.text for p in passages], kind="passage")
        file_id = store.upsert_file(**common, hash=digest, status=result.status, note=result.note,
                                    chunks=len(passages), ocr=result.ocr_used, vectors=vectors, chunk_rows=passages)
        self._tag(file_id, name, "\n".join(p.text for p in passages[:8]),
                  "\n".join(p.text for p in passages[8:40]))
        if result.status in ("error", "timeout"):
            self.state["failed"] += 1
        self.state["added" if row is None else "updated"] += 1
