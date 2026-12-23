"""
Carrying out a plan, carefully.

* Every operation is written to a journal (the app's database) *before* it
  runs, then marked done, so a crash or power cut never loses track.
* Same-drive moves are a rename (instant). Moves to another drive copy to a
  temporary name, check the copy byte for byte (size and BLAKE2 hash of every
  file), rename it into place and only then remove the original. If the
  original can't be removed (in use), both copies stay and the journal says so.
* A file that changed since the preview is skipped.
* Deletions only ever go to the Recycle Bin (trash.py).
* Folders emptied by the moves (and only those) are removed, and recreated on undo.
* Undo moves everything back that is still where the run put it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
from typing import Optional

import fs_safe
import private_area
import safety
import trash
import unfinished
import work

log = logging.getLogger("storageSense.organiser")
PART = ".wss-part"


def ensure_tables(conn) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS organiser_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, finished REAL,
            status TEXT NOT NULL, summary TEXT, undone INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS organiser_ops (
            run_id INTEGER NOT NULL, seq INTEGER NOT NULL, action TEXT NOT NULL, src TEXT NOT NULL,
            dst TEXT, size INTEGER, mtime REAL, unit INTEGER NOT NULL DEFAULT 0, source_root TEXT,
            status TEXT NOT NULL DEFAULT 'pending', error TEXT, PRIMARY KEY (run_id, seq));
        CREATE TABLE IF NOT EXISTS organiser_dirs (run_id INTEGER NOT NULL, path TEXT NOT NULL);
    """)
    conn.commit()


def file_hash(path: str) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            _go_on()
            h.update(block)
    return h.hexdigest()


def _go_on() -> None:
    """Between two blocks of a copy: the original is still there, so stopping is safe."""
    if work.stopping():
        raise work.Cancelled("stopped")


def _copy(src: str, dst: str) -> str:
    """shutil.copy2 that can be stopped in the middle of a big file."""
    if os.path.islink(src):
        return shutil.copy2(src, dst, follow_symlinks=False)
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        while True:
            _go_on()
            block = fin.read(4 << 20)
            if not block:
                break
            fout.write(block)
    shutil.copystat(src, dst)
    return dst


def _same_volume(src: str, dst_dir: str) -> bool:
    probe = dst_dir
    while not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return False
        probe = parent
    try:
        return os.stat(src).st_dev == os.stat(probe).st_dev
    except OSError:
        return False


class MoveError(Exception):
    pass


def move_file(src: str, dst: str) -> str:
    """Move one file. Returns 'moved' or 'copied_original_kept'. Never overwrites."""
    if os.path.lexists(dst):
        raise MoveError("a file with that name appeared at the destination")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if _same_volume(src, os.path.dirname(dst)):
        os.rename(src, dst)
        return "moved"
    tmp = dst + PART
    work.part(tmp)
    try:
        _copy(src, tmp)
        if os.path.getsize(src) != os.path.getsize(tmp) or file_hash(src) != file_hash(tmp):
            raise MoveError("the copy did not match the original")
        os.rename(tmp, dst)
    except BaseException:
        if os.path.exists(tmp):
            fs_safe.remove_file(tmp)
        raise
    try:
        fs_safe.remove_file(src)          # clears a read-only mark if needed
    except OSError:
        return "copied_original_kept"
    return "moved"


def move_tree(src: str, dst: str, left_out: Optional[list] = None) -> str:
    """Move a whole folder; across drives every file is verified before the original goes."""
    if os.path.lexists(dst):
        raise MoveError("a folder with that name appeared at the destination")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if _same_volume(src, os.path.dirname(dst)):
        os.rename(src, dst)
        return "moved"
    tmp = dst + PART
    work.part(tmp)
    try:
        shutil.copytree(src, tmp, symlinks=True, copy_function=_copy)
        for dirpath, _dirs, names in os.walk(src):
            rel = os.path.relpath(dirpath, src)
            for n in names:
                a, b = os.path.join(dirpath, n), os.path.join(tmp, rel, n)
                if os.path.getsize(a) != os.path.getsize(b) or file_hash(a) != file_hash(b):
                    raise MoveError(f"the copy of {n} did not match the original")
        os.rename(tmp, dst)
    except BaseException:
        if os.path.exists(tmp):
            fs_safe.remove_verified_tree(tmp)      # copies of read-only files too
        raise
    # Remove the original file by file (never half-way like rmtree): read-only
    # files are cleared first; anything in use stays and is reported.
    left = fs_safe.remove_verified_tree(src, dst)
    if left:
        if left_out is not None:
            left_out.extend(left)
        return "partial"
    return "moved"


def _unchanged(op: dict) -> bool:
    try:
        st = os.stat(op["src"])
    except OSError:
        return False
    if op.get("unit"):
        return os.path.isdir(op["src"])
    return st.st_size == op["size"] and abs(st.st_mtime - (op.get("mtime") or st.st_mtime)) < 2


def _remove_emptied(parents: set[str], roots: set[str], run_id: int, conn) -> int:
    """Remove folders the run emptied, walking up to (not including) the source roots."""
    removed = 0
    roots_n = {safety.normalize(r) for r in roots}
    for start in sorted(parents, key=len, reverse=True):
        d = start
        while d and safety.normalize(d) not in roots_n and any(
                safety.normalize(d).startswith(r + "\\") for r in roots_n):
            try:
                if os.listdir(d) or safety.check_modifiable(d):
                    break
                os.rmdir(d)
                conn.execute("INSERT INTO organiser_dirs VALUES (?,?)", (run_id, d))
                removed += 1
            except OSError:
                break
            d = os.path.dirname(d)
    conn.commit()
    return removed


def mark_interrupted(conn) -> list[int]:
    """Runs still marked running when Adukku starts were cut off: close them, and
    say which ones have a file that was on its way (see repair). Reads no drive."""
    ensure_tables(conn)
    conn.execute("""UPDATE organiser_ops SET status='skipped', error='the run was interrupted'
                    WHERE status='pending' AND run_id IN (SELECT id FROM organiser_runs WHERE status='running')""")
    conn.execute("UPDATE organiser_runs SET status='interrupted', finished=? WHERE status='running'", (time.time(),))
    conn.commit()
    return [r[0] for r in conn.execute("SELECT DISTINCT run_id FROM organiser_ops WHERE status='running' ORDER BY run_id")]


class Runner:
    """One run at a time, in a background thread, with progress and cancel."""

    def __init__(self, connect):
        self.connect = connect            # () -> sqlite3 connection to the app database
        self._thread: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self.state = {"state": "idle"}

    def run_of(self, kind: str, ops: list[dict]) -> work.Work:
        """What this run is, for copies that look whether to stop and for the note
        that is left if Adukku is closed half-way."""
        label = {"undo": "Putting organised files back"}.get(kind, "Organising your files")
        w = work.Work(label, changes=True)
        w.stop_asked = self._cancel
        w.total = len(ops)
        w.note = unfinished.Note(label, total=len(ops), safe=(
            "Files that were not moved yet are in their old place, and an original only goes once its copy "
            "is complete. You can undo the finished part in Organise my PC."))
        return w

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, ops: list[dict], summary: dict, remove_empty: bool = True, kind: str = "apply",
              run_id: Optional[int] = None) -> int:
        if self.running:
            raise RuntimeError("Another organise run is still going")
        conn = self.connect()
        try:
            ensure_tables(conn)
            if run_id is None:
                run_id = conn.execute("INSERT INTO organiser_runs(created, status, summary) VALUES (?,?,?)",
                                      (time.time(), "running", json.dumps(summary))).lastrowid
                conn.executemany(
                    "INSERT INTO organiser_ops(run_id, seq, action, src, dst, size, mtime, unit, source_root) VALUES (?,?,?,?,?,?,?,?,?)",
                    [(run_id, i, o["action"], o["src"], o.get("dst"), o["size"], o.get("mtime"), int(bool(o.get("unit"))),
                      o.get("source_root")) for i, o in enumerate(ops)])
                conn.commit()
        finally:
            conn.close()
        self._cancel.clear()
        self.state = {"state": "running", "kind": kind, "run_id": run_id, "done": 0, "total": len(ops),
                      "bytes_done": 0, "bytes_total": sum(o["size"] for o in ops), "moved": 0, "recycled": 0,
                      "skipped": 0, "failed": 0, "kept_both": 0, "current": None, "errors": []}
        target = self._apply if kind == "apply" else self._undo

        def run():
            w = self.run_of(kind, ops)
            try:
                with work.doing(w):
                    target(run_id, ops, remove_empty)
            finally:
                w.note.close()
        self._thread = threading.Thread(target=run, daemon=True, name="organiser-" + kind)
        self._thread.start()
        return run_id

    def cancel(self) -> None:
        self._cancel.set()

    def wait(self, timeout: Optional[float] = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _mark(self, conn, run_id: int, seq: int, status: str, error: Optional[str] = None) -> None:
        conn.execute("UPDATE organiser_ops SET status=?, error=? WHERE run_id=? AND seq=?", (status, error, run_id, seq))
        conn.commit()

    def _fail(self, msg: str) -> None:
        self.state["failed"] += 1
        if len(self.state["errors"]) < 50:
            self.state["errors"].append(msg)

    def _apply(self, run_id: int, ops: list[dict], remove_empty: bool) -> None:
        conn = self.connect()
        parents, roots = set(), set()
        still_full = set()    # source folders that still hold something (for "relocate")
        try:
            for seq, op in enumerate(ops):
                if self._cancel.is_set():
                    self.state["state"] = "cancelled"
                    break
                self.state["current"] = op["src"]
                try:
                    if op["action"] == "relocate":
                        from . import known_folders
                        name = (op.get("source_root") or "").split(":", 1)[-1]
                        if op["src"] in still_full:
                            self.state["skipped"] += 1
                            self._mark(conn, run_id, seq, "skipped",
                                       "some items are still in the old folder (in use?); the location was not changed")
                            self._fail(f"{name}: not moved, because some items are still in use. Close the apps "
                                       f"using them and try again, or Undo")
                        else:
                            os.makedirs(op["dst"], exist_ok=True)
                            self._mark(conn, run_id, seq, "running")
                            known_folders.set_location(name, op["dst"])
                            self.state["relocated"] = self.state.get("relocated", 0) + 1
                            self._mark(conn, run_id, seq, "done")
                    elif not _unchanged(op):
                        self.state["skipped"] += 1
                        still_full.add(op.get("source_root"))
                        self._mark(conn, run_id, seq, "skipped", "changed or gone since the preview")
                    elif op["action"] == "recycle":
                        with work.doing(None):      # counted here, not in there
                            res = trash.trash_paths([op["src"]])
                        if res["count"]:
                            self.state["recycled"] += 1
                            self._mark(conn, run_id, seq, "done")
                        else:
                            why = (res["skipped"] + res["errors"] or ["could not be recycled"])[0]
                            self.state["skipped"] += 1
                            self._mark(conn, run_id, seq, "skipped", str(why))
                    elif op["action"] == "move":
                        problem = safety.check_modifiable(op["src"]) or safety.check_destination(op["dst"])
                        if problem:
                            raise MoveError(problem)
                        # Journal first: if the app is closed or the power goes now,
                        # the next start knows this one was on its way (repair).
                        self._mark(conn, run_id, seq, "running")
                        left: list = []
                        how = move_tree(op["src"], op["dst"], left) if op.get("unit") else move_file(op["src"], op["dst"])
                        if how == "partial":
                            self.state["partial"] = self.state.get("partial", 0) + 1
                            still_full.add(op.get("source_root"))
                            self._mark(conn, run_id, seq, "partial",
                                       f"{len(left)} item(s) could not be removed from the original (in use or "
                                       f"protected), so both copies are kept. First: {left[0]}")
                            self._fail(f"{os.path.basename(op['src'])}: moved, but {len(left)} item(s) stayed in the "
                                       f"original folder (in use?). Both copies are kept; Undo puts it back together.")
                        elif how == "moved":
                            self.state["moved"] += 1
                            parents.add(os.path.dirname(op["src"]))
                            if op.get("source_root"):
                                roots.add(op["source_root"])
                            self._mark(conn, run_id, seq, "done")
                        else:
                            self.state["kept_both"] += 1
                            still_full.add(op.get("source_root"))
                            self._mark(conn, run_id, seq, "copied", "copied; the original is in use and was kept")
                except work.Cancelled:    # in the middle of a copy: the copy is gone, the original stayed
                    self.state["state"] = "cancelled"
                    self._mark(conn, run_id, seq, "skipped", "stopped")
                    break
                except Exception as exc:  # one file never stops the run
                    still_full.add(op.get("source_root"))
                    self._fail(f"{os.path.basename(op['src'])}: {exc}")
                    self._mark(conn, run_id, seq, "failed", str(exc)[:300])
                self.state["done"] = seq + 1
                self.state["bytes_done"] += op["size"]
                work.item_done()
            if remove_empty and parents:
                self.state["emptied_folders_removed"] = _remove_emptied(parents, roots, run_id, conn)
            for op in ops:
                if op.get("folder_type") == "private" and op.get("dst") and os.path.isdir(op["dst"]):
                    private_area.mark(os.path.dirname(op["dst"]))
            status = "cancelled" if self.state["state"] == "cancelled" else "done"
            conn.execute("UPDATE organiser_runs SET status=?, finished=? WHERE id=?", (status, time.time(), run_id))
            conn.commit()
            self.state["state"] = status
        except Exception as exc:
            log.exception("organiser run failed")
            self.state.update(state="error", error=str(exc))
        finally:
            self.state["current"] = None
            conn.close()

    def _undo(self, run_id: int, ops: list[dict], _remove_empty: bool) -> None:
        conn = self.connect()
        try:
            for d in [r[0] for r in conn.execute("SELECT path FROM organiser_dirs WHERE run_id=?", (run_id,))]:
                os.makedirs(d, exist_ok=True)
            for i, op in enumerate(ops):
                if self._cancel.is_set():
                    self.state["state"] = "cancelled"
                    break
                self.state["current"] = op["dst"]
                try:
                    if op["action"] == "relocate":
                        from . import known_folders
                        known_folders.set_location((op.get("source_root") or "").split(":", 1)[-1], op["src"])
                        self._mark(conn, run_id, op["seq"], "undone")
                        self.state["done"] = i + 1
                        continue
                    if not os.path.lexists(op["dst"]):
                        raise MoveError("no longer where the run put it")
                    if op.get("status") in ("partial", "copied"):
                        # The original is (partly) still there: bring the copy back into it.
                        problems = fs_safe.merge_back(op["dst"], op["src"])
                        if problems:
                            raise MoveError(problems[0])
                        self.state["moved"] += 1
                        self._mark(conn, run_id, op["seq"], "undone")
                        self.state["done"] = i + 1
                        continue
                    if os.path.lexists(op["src"]):
                        raise MoveError("something new is at the original place")
                    (move_tree if op.get("unit") else move_file)(op["dst"], op["src"])
                    self.state["moved"] += 1
                    self._mark(conn, run_id, op["seq"], "undone")
                    work.item_done()
                except work.Cancelled:
                    self.state["state"] = "cancelled"
                    break
                except Exception as exc:
                    self._fail(f"{os.path.basename(op['src'])}: {exc}")
                self.state["done"] = i + 1
                self.state["bytes_done"] += op["size"]
            # folders the run created and that are now empty again
            for op in ops:
                d = os.path.dirname(op["dst"])
                while d and os.path.isdir(d) and not os.listdir(d) and not safety.check_modifiable(d):
                    try:
                        os.rmdir(d)
                    except OSError:
                        break
                    d = os.path.dirname(d)
            conn.execute("UPDATE organiser_runs SET undone=1 WHERE id=?", (run_id,))
            conn.commit()
            if self.state["state"] != "cancelled":
                self.state["state"] = "done"
        except Exception as exc:
            log.exception("organiser undo failed")
            self.state.update(state="error", error=str(exc))
        finally:
            self.state["current"] = None
            conn.close()

    def undo(self, run_id: int) -> int:
        conn = self.connect()
        try:
            ensure_tables(conn)
            rows = conn.execute("""SELECT seq, src, dst, size, unit, action, source_root, status FROM organiser_ops
                                   WHERE run_id=? AND action IN ('move', 'relocate')
                                         AND status IN ('done', 'partial', 'copied')
                                   ORDER BY seq DESC""", (run_id,)).fetchall()
        finally:
            conn.close()
        ops = [{"seq": r[0], "src": r[1], "dst": r[2], "size": r[3] or 0, "unit": bool(r[4]), "action": r[5],
                "source_root": r[6], "status": r[7]} for r in rows]
        return self.start(ops, {}, kind="undo", run_id=run_id)


def _settle(op) -> tuple[str, Optional[str]]:
    """What really happened to an operation that was on its way: (status, error)."""
    action, src, dst, source_root = op
    if action == "relocate":
        from . import known_folders
        done = known_folders.current((source_root or "").split(":", 1)[-1]) == dst
        return ("done", None) if done else ("failed", "interrupted")
    if action != "move" or not dst:
        return "failed", "interrupted"
    unfinished.remove_part(dst + PART)               # our own half-made copy
    if not os.path.lexists(dst):
        return "failed", "interrupted before it finished; the original was not touched"
    if os.path.lexists(src):
        return "partial", "interrupted while removing the original; both copies are kept"
    return "done", None


def repair(connect, run_ids: list[int]) -> None:
    """Record every operation that was on its way as it really is on disk, and
    remove half-made copies. Undo then works for everything that did move."""
    conn = connect()
    try:
        for run_id in run_ids:
            for seq, *op in conn.execute("""SELECT seq, action, src, dst, source_root FROM organiser_ops
                                            WHERE run_id=? AND status='running'""", (run_id,)).fetchall():
                status, error = _settle(op)
                conn.execute("UPDATE organiser_ops SET status=?, error=? WHERE run_id=? AND seq=?",
                             (status, error, run_id, seq))
                conn.commit()
    finally:
        conn.close()
