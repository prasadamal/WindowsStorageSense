"""
File browser operations that need more than one request: copy and move with
progress, pause and cancel; a choice when names clash; and undo.

Safety rules (same as the rest of the app):
* nothing is ever overwritten in place: "Replace" first sends the existing
  item to the Recycle Bin, so it can be restored;
* a copy is written to a temporary "<name>.adukku-part" file and only renamed
  into place when complete; a cancelled copy leaves no half files;
* a move between drives deletes the original only after the copy has been
  checked byte for byte;
* links and junctions inside folders are not followed (they can loop or point
  into system folders); they are reported as skipped.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import fs_safe
import safety
from safety import check_destination, check_modifiable, normalize, validate_file_name
from trash import trash_paths
import drives
import unfinished
import work

PART = ".adukku-part"
CHUNK = 4 << 20
CONFLICT_POLICIES = ("replace", "skip", "keep_both")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _same_place(a: str, b: str) -> bool:
    return normalize(a) == normalize(b)


def _inside(child: str, parent: str) -> bool:
    c, p = normalize(child), normalize(parent)
    return c == p or c.startswith(p.rstrip("\\") + "\\")


def unique_name(folder: str, name: str, is_dir: bool) -> str:
    stem, suffix = (name, "") if is_dir else os.path.splitext(name)
    candidate, n = name, 1
    while os.path.lexists(os.path.join(folder, candidate)):
        candidate = f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def same_volume(src: str, dst_dir: str) -> bool:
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


def _alive() -> None:
    """Called often by everything a transfer does: notes that it is moving, and
    ends it when Cancel was pressed. Also works inside other requests."""
    job = getattr(_transfer, "job", None)
    if job is not None:
        job._checkpoint()
    else:
        work.check()


_transfer = threading.local()


def _hash(path: str) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            _alive()
            h.update(block)
    return h.hexdigest()


def is_link(path: str) -> bool:
    """Symlink or folder junction (Python 3.11's islink misses junctions)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return os.path.islink(path) or getattr(st, "st_reparse_tag", 0) == 0xA0000003


def walk(top: str):
    """os.walk that never steps into links or junctions."""
    for dirpath, dirs, names in os.walk(top):
        _alive()
        dirs[:] = [d for d in dirs if not is_link(os.path.join(dirpath, d))]
        yield dirpath, dirs, names


def _tree_size(path: str) -> tuple[int, int]:
    """(bytes, files) under *path*, not following links."""
    if not os.path.isdir(path) or is_link(path):
        try:
            return os.lstat(path).st_size, 1
        except OSError:
            return 0, 1
    total = files = 0
    for dirpath, _dirs, names in walk(path):
        for n in names:
            try:
                total += os.lstat(os.path.join(dirpath, n)).st_size
            except OSError:
                pass
            files += 1
    return total, files


# ---------------------------------------------------------------------------
# Planning: what would happen, and which names clash
# ---------------------------------------------------------------------------

def plan_transfer(paths: list[str], destination: str, mode: str) -> dict:
    if mode not in ("copy", "move"):
        raise ValueError("mode must be copy or move")
    problems, items, conflicts = [], [], []
    reason = check_destination(destination)
    if reason or not os.path.isdir(destination):
        return {"items": [], "conflicts": [], "problems": [f"{destination}: {reason or 'not a folder'}"]}
    for src in dict.fromkeys(p for p in paths if p):
        if not os.path.lexists(src):
            problems.append(f"{src}: no longer exists")
            continue
        if mode == "move":
            reason = check_modifiable(src)
            if reason:
                problems.append(f"{src}: {reason}")
                continue
        if os.path.isdir(src) and _inside(destination, src):
            problems.append(f"{src}: cannot put a folder inside itself")
            continue
        name = os.path.basename(src.rstrip("\\/")) or src
        target = os.path.join(destination, name)
        same_folder = _same_place(os.path.dirname(src.rstrip("\\/")), destination)
        if mode == "move" and same_folder:
            continue  # already there
        clash = os.path.lexists(target) and not same_folder
        item = {"src": src, "name": name, "is_dir": os.path.isdir(src), "conflict": clash,
                "same_folder": same_folder}
        if clash:
            conflicts.append({"name": name, "src": src, "target": target,
                              "src_is_dir": item["is_dir"], "target_is_dir": os.path.isdir(target)})
        items.append(item)
    return {"items": items, "conflicts": conflicts, "problems": problems}


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------

_undo_lock = threading.Lock()
_undo: list[dict] = []
UNDO_LIMIT = 50


def record_undo(kind: str, label: str, **data) -> None:
    with _undo_lock:
        _undo.append({"kind": kind, "label": label, "at": time.time(), **data})
        del _undo[:-UNDO_LIMIT]


def last_undo() -> Optional[dict]:
    with _undo_lock:
        return dict(_undo[-1]) if _undo else None


def clear_undo() -> None:
    with _undo_lock:
        _undo.clear()


def undo_last(restore_from_bin=None) -> dict:
    """Reverse the most recent change. ``restore_from_bin(paths, since)`` is used
    to bring back deleted items (the Recycle Bin module provides it)."""
    with _undo_lock:
        if not _undo:
            return {"undone": None, "errors": ["Nothing to undo"]}
        op = _undo.pop()
    errors: list[str] = []
    kind = op["kind"]
    if kind == "rename":
        new, old = op["new"], op["old"]
        if os.path.lexists(old):
            errors.append(f"{os.path.basename(old)} already exists, so the name was not changed back")
        elif not os.path.lexists(new):
            errors.append(f"{os.path.basename(new)} is no longer there")
        else:
            os.rename(new, old)
    elif kind == "new_folder":
        path = op["path"]
        try:
            os.rmdir(path)  # only if still empty
        except OSError:
            errors.append(f"{os.path.basename(path)} is not empty any more, so it was kept")
    elif kind == "copy":
        res = trash_paths([p for p in op["created"] if os.path.lexists(p)])
        errors += res["skipped"] + res["errors"]
    elif kind == "move":
        for original, now in op["moves"]:
            if not os.path.lexists(now):
                errors.append(f"{os.path.basename(now)} is no longer there")
                continue
            if os.path.lexists(original):
                # Part of the original stayed (a file was in use, or the move was
                # interrupted): put the two halves back together, replacing nothing.
                try:
                    errors += fs_safe.merge_back(now, original)
                except OSError as exc:
                    errors.append(f"{os.path.basename(now)}: {exc}")
                continue
            try:
                os.makedirs(os.path.dirname(original), exist_ok=True)
                if same_volume(now, os.path.dirname(original)):
                    os.rename(now, original)
                else:
                    _verified_move(now, original)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{os.path.basename(now)}: {exc}")
    elif kind == "delete":
        if restore_from_bin is None:
            errors.append("Open the Recycle Bin to restore these")
        else:
            res = restore_from_bin(op["paths"], op["at"] - 5)
            errors += res.get("errors", [])
    return {"undone": op["label"], "errors": errors}


def _verified_move(src: str, dst: str) -> None:
    """Used by undo for cross-drive moves back."""
    tmp = dst + PART
    work.part(tmp)
    if os.path.isdir(src):
        shutil.copytree(src, tmp, symlinks=True)
        for dirpath, _d, names in walk(src):
            rel = os.path.relpath(dirpath, src)
            for n in names:
                a, b = os.path.join(dirpath, n), os.path.join(tmp, rel, n)
                if os.path.islink(a):
                    continue
                if _hash(a) != _hash(b):
                    shutil.rmtree(tmp, ignore_errors=True)
                    raise OSError(f"the copy of {n} did not match")
        os.rename(tmp, dst)
        left = fs_safe.remove_verified_tree(src, dst)
        if left:
            raise OSError(f"moved back, but {len(left)} item(s) could not be removed from {src} (in use?); "
                          f"both copies are kept")
    else:
        shutil.copy2(src, tmp)
        if _hash(src) != _hash(tmp):
            os.remove(tmp)
            raise OSError("the copy did not match")
        os.rename(tmp, dst)
        fs_safe.remove_file(src)


# ---------------------------------------------------------------------------
# Transfer jobs
# ---------------------------------------------------------------------------

class Cancelled(Exception):
    pass


class DriveGone(Exception):
    """The disk was pulled out, or the share went away, in the middle of the job."""


@dataclass
class TransferJob:
    id: int
    mode: str
    paths: list
    destination: str
    conflict: str
    state: str = "preparing"  # preparing, running, paused, cancelling, done, cancelled, failed
    total_bytes: int = 0
    done_bytes: int = 0
    total_files: int = 0
    done_files: int = 0
    current: str = ""
    started: float = field(default_factory=time.time)
    finished: Optional[float] = None
    errors: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    replaced: list = field(default_factory=list)
    created: list = field(default_factory=list)
    moves: list = field(default_factory=list)
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _run: threading.Event = field(default_factory=threading.Event, repr=False)
    _beat: float = field(default_factory=time.monotonic, repr=False)
    _thread: Optional[int] = field(default=None, repr=False)
    _copying: bool = field(default=False, repr=False)
    _note: Optional[unfinished.Note] = field(default=None, repr=False)

    @property
    def volumes(self) -> tuple:
        return tuple(sorted({drives.volume_of(p) for p in [*self.paths[:200], self.destination] if os.path.isabs(p)}))

    def silent_drives(self) -> list:
        """The drives this is waiting for that say nothing."""
        if self.finished or self.state == "paused" or time.monotonic() - self._beat < 2:
            return []
        return drives.not_answering(self.volumes)

    def public(self) -> dict:
        elapsed = max(0.001, (self.finished or time.time()) - self.started)
        speed = self.done_bytes / elapsed
        silent = self.silent_drives()
        left = (self.total_bytes - self.done_bytes) / speed if speed > 0 and self.state == "running" and not silent \
            else None
        return {
            "id": self.id, "mode": self.mode, "destination": self.destination, "state": self.state,
            "total_bytes": self.total_bytes, "done_bytes": self.done_bytes,
            "total_files": self.total_files, "done_files": self.done_files,
            "current": self.current, "count": len(self.paths),
            "bytes_per_second": round(speed), "seconds_left": round(left) if left is not None else None,
            "errors": self.errors[-50:], "skipped": self.skipped[-50:], "replaced": self.replaced[-50:],
            "error_count": len(self.errors), "skipped_count": len(self.skipped),
            "started": self.started, "finished": self.finished, "silent_drives": silent,
        }

    # -- control ---------------------------------------------------------
    def _checkpoint(self) -> None:
        self._beat = time.monotonic()
        if self._cancel.is_set():
            raise Cancelled()
        if not self._run.is_set():
            self.state = "paused"
            while not self._run.wait(0.2):
                if self._cancel.is_set():
                    raise Cancelled()
            self.state = "running"

    # -- copying ---------------------------------------------------------
    def _copy_file(self, src: str, dst: str) -> None:
        tmp = dst + PART
        self.current = os.path.basename(src)
        if self._note is not None:
            self._note.part(tmp)
        self._copying = True
        try:
            with open(src, "rb") as fin, open(tmp, "wb") as fout:
                while True:
                    self._checkpoint()
                    block = fin.read(CHUNK)
                    if not block:
                        break
                    fout.write(block)
                    self.done_bytes += len(block)
            shutil.copystat(src, tmp)
            self._copying = False
            self._checkpoint()
            if os.path.lexists(dst):
                raise OSError("an item with that name appeared in the destination")
            os.rename(tmp, dst)
        except BaseException as exc:
            self._copying = False
            try:
                os.remove(tmp)
            except OSError:
                pass
            if self._cancel.is_set() and isinstance(exc, OSError):
                raise Cancelled() from exc      # Cancel pulled it out of a read that was stuck
            raise
        self.done_files += 1

    def _make_room(self, target: str) -> None:
        """Send the item that is in the way to the Recycle Bin (Replace)."""
        res = trash_paths([target])
        if res["paths"]:
            self.replaced.append(target)
            return
        reason = (res["skipped"] + res["errors"] or [f"{target}: could not be replaced"])[0]
        raise OSError(reason)

    def _copy_tree(self, src: str, dst: str, merge: bool) -> None:
        if not os.path.isdir(dst):
            os.makedirs(dst)
        for entry in sorted(os.scandir(src), key=lambda e: e.name.lower()):
            self._checkpoint()
            s, d = entry.path, os.path.join(dst, entry.name)
            if entry.is_symlink() or _is_junction(entry):
                self.skipped.append(f"{s}: link or junction, not followed")
                continue
            try:
                if entry.is_dir():
                    if os.path.lexists(d) and not os.path.isdir(d):
                        if not self._resolve_clash(s, d, merge):
                            continue
                    self._copy_tree(s, d, merge)
                else:
                    if os.path.lexists(d):
                        if not self._resolve_clash(s, d, merge):
                            continue
                    self._copy_file(s, d)
            except (Cancelled, DriveGone):
                raise
            except Exception as exc:  # noqa: BLE001
                self._stop_if_gone(exc, s, d)
                self.errors.append(f"{s}: {exc}")
        shutil.copystat(src, dst)

    def _stop_if_gone(self, exc: Exception, *paths: str) -> None:
        """A pulled USB disk fails every file that is left: say it once and stop."""
        if not isinstance(exc, OSError):
            return
        for volume in dict.fromkeys(drives.volume_of(p) for p in paths):
            if not os.path.exists(drives.root_of(volume)):
                left = self.total_files - self.done_files
                raise DriveGone(f"Drive {volume} is no longer there. {left:,} file{'s were' if left != 1 else ' was'} "
                                f"not finished. One half copy may be left on it, with a name that ends in {PART}."
                                ) from exc

    def _resolve_clash(self, src: str, dst: str, merge: bool) -> bool:
        """Inside a merge: True to go ahead (old item recycled), False to skip."""
        if self.conflict == "skip":
            self.skipped.append(f"{src}: already exists in the destination")
            size, n = _tree_size(src)
            self.done_files += n
            self.done_bytes += size
            return False
        self._make_room(dst)
        return True

    # -- the job ---------------------------------------------------------
    def run(self) -> None:
        self._run.set()
        self._thread = threading.get_native_id()
        _transfer.job = self
        n = len(self.paths)
        verb = "copying" if self.mode == "copy" else "moving"
        self._note = unfinished.Note(
            f"{verb} {n} item{'s' if n != 1 else ''} to {self.destination}", total=n,
            safe=("The originals were not touched." if self.mode == "copy" else
                  "An original is removed only after its copy is complete, so what was not finished is still in "
                  "its old place."))
        try:
            plan = plan_transfer(self.paths, self.destination, self.mode)
            self.errors += plan["problems"]
            sizes = {i["src"]: _tree_size(i["src"]) for i in plan["items"]}
            self.total_bytes = sum(b for b, _ in sizes.values())
            self.total_files = sum(n for _, n in sizes.values())
            self.state = "running"
            for item in plan["items"]:
                self._checkpoint()
                self._save_journal(os.path.join(self.destination, item["name"]))
                try:
                    self._one(item, sizes[item["src"]])
                    self._note.item()
                except (Cancelled, DriveGone):
                    raise
                except Exception as exc:  # noqa: BLE001
                    self._stop_if_gone(exc, item["src"], self.destination)
                    self.errors.append(f"{item['src']}: {exc}")
            self.state = "done"
        except Cancelled:
            self.state = "cancelled"
        except Exception as exc:  # noqa: BLE001
            self.errors.append(str(exc))
            self.state = "failed"
        finally:
            self.current = ""
            self._thread = None
            self.finished = time.time()
            _transfer.job = None
            self._note.close()
            self._record()
            self._drop_journal()

    def _one(self, item: dict, size: tuple[int, int]) -> None:
        src, name, is_dir = item["src"], item["name"], item["is_dir"]
        target = os.path.join(self.destination, name)
        merge = False
        if item["same_folder"]:  # copy into the same folder: always a new name
            target = os.path.join(self.destination, unique_name(self.destination, name, is_dir))
        elif os.path.lexists(target):
            if self.conflict == "skip":
                self.skipped.append(f"{src}: already exists in the destination")
                self.done_bytes += size[0]
                self.done_files += size[1]
                return
            if self.conflict == "keep_both":
                target = os.path.join(self.destination, unique_name(self.destination, name, is_dir))
            elif is_dir and os.path.isdir(target):
                merge = True  # Replace on folders merges, like File Explorer
            else:
                self._make_room(target)

        if self.mode == "move" and not merge and same_volume(src, self.destination):
            self.current = name
            os.rename(src, target)  # instant on the same drive
            self.done_bytes += size[0]
            self.done_files += size[1]
            self.moves.append((src, target))
            return

        if is_dir:
            self._copy_tree(src, target, merge)
        else:
            self._copy_file(src, target)

        if self.mode == "copy":
            if not merge:
                self.created.append(target)
            return
        # Move across drives (or a merge): delete originals only after checking.
        self._remove_verified(src, target)
        if not merge:
            self.moves.append((src, target))

    def _remove_verified(self, src: str, target: str) -> None:
        """Delete originals only where the copy matches byte for byte; read-only
        files are cleared first; anything in use stays and is reported."""
        self.current = "Checking " + os.path.basename(src)
        self._checkpoint()
        if os.path.isdir(src):
            left = fs_safe.remove_verified_tree(src, target)
            if left:
                self.errors.append(f"{src}: {len(left)} item(s) were kept in the original folder (in use, a link, "
                                   f"or the copy did not match). First: {left[0]}")
        elif fs_safe.same_file(src, target):
            try:
                fs_safe.remove_file(src)
            except OSError as exc:
                self.errors.append(f"{src}: copied, but the original could not be removed ({exc})")
        else:
            self.errors.append(f"{src}: the copy did not match, so the original was kept")

    # -- journal: lets the next start clean up and offer Undo after a crash --
    def _journal_path(self) -> str:
        return os.path.join(journal_dir(), f"{int(self.started * 1000)}-{self.id}.json")

    def _save_journal(self, current_target: Optional[str] = None) -> None:
        try:
            os.makedirs(journal_dir(), exist_ok=True)
            tmp = self._journal_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"mode": self.mode, "count": len(self.paths), "paths": self.paths, "destination": self.destination,
                           "created": self.created, "moves": self.moves, "current": current_target}, f)
            os.replace(tmp, self._journal_path())
        except OSError:
            pass

    def _drop_journal(self) -> None:
        try:
            os.remove(self._journal_path())
        except OSError:
            pass

    def _record(self) -> None:
        n = len(self.paths)
        what = f"{n} item{'s' if n != 1 else ''}"
        if self.mode == "copy" and self.created:
            record_undo("copy", f"Copy of {what}", created=list(self.created))
        elif self.mode == "move" and self.moves:
            record_undo("move", f"Move of {what}", moves=list(self.moves))


IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


def _is_junction(entry: os.DirEntry) -> bool:
    """Folder junctions only. Other reparse points (OneDrive files, dedup) are
    ordinary files to copy, so they must not be caught here."""
    try:
        if not entry.is_dir(follow_symlinks=False):
            return False
        return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


_jobs: dict[int, TransferJob] = {}
_ids = itertools.count(1)
_jobs_lock = threading.Lock()


def start_transfer(paths: list[str], destination: str, mode: str, conflict: str = "keep_both",
                   wait: bool = False) -> dict:
    if mode not in ("copy", "move"):
        raise ValueError("mode must be copy or move")
    if conflict not in CONFLICT_POLICIES:
        raise ValueError("conflict must be replace, skip or keep_both")
    job = TransferJob(next(_ids), mode, list(paths), destination, conflict)
    with _jobs_lock:
        _jobs[job.id] = job
        finished = [j for j in _jobs.values() if j.finished and time.time() - j.finished > 3600]
        for j in finished:
            _jobs.pop(j.id, None)
    if wait:
        job.run()
    else:
        threading.Thread(target=job.run, name=f"transfer-{job.id}", daemon=True).start()
    return job.public()


def _pull_out(job: TransferJob) -> None:
    """A copy that is stuck in one read or write cannot look at Cancel. Only the
    half copy under its temporary name is affected; the original is only read."""
    for _ in range(40):
        time.sleep(0.5)
        if job.finished:
            return
        if job._copying and time.monotonic() - job._beat > 1.5:
            drives.cancel_io(job._thread)


def busy() -> list[str]:
    return [("Copying" if j.mode == "copy" else "Moving") + f" files to {j.destination}"
            for j in list(_jobs.values()) if not j.finished]


def stop_all() -> None:
    for job in list(_jobs.values()):
        if not job.finished:
            control(job.id, "cancel")


work.background_jobs.append(busy)
work.background_stops.append(stop_all)


def get_job(job_id: int) -> Optional[TransferJob]:
    return _jobs.get(job_id)


def list_jobs() -> list[dict]:
    return [j.public() for j in sorted(_jobs.values(), key=lambda j: -j.id)]


def control(job_id: int, action: str) -> dict:
    job = _jobs.get(job_id)
    if not job:
        raise KeyError(job_id)
    if action == "pause":
        job._run.clear()
    elif action == "resume":
        job._run.set()
    elif action == "cancel":
        job._cancel.set()
        job._run.set()
        if not job.finished:
            job.state = "cancelling"
            threading.Thread(target=_pull_out, args=(job,), name="cancel-transfer", daemon=True).start()
    else:
        raise ValueError(action)
    return job.public()


# ---------------------------------------------------------------------------
# Rename / new folder with undo
# ---------------------------------------------------------------------------

def rename_with_undo(path: str, new_name: str) -> str:
    reason = validate_file_name(new_name) or check_modifiable(path)
    if reason:
        raise PermissionError(f"Cannot rename: {reason}")
    if not os.path.lexists(path):
        raise FileNotFoundError(path)
    new_path = os.path.join(os.path.dirname(path), new_name)
    if os.path.lexists(new_path) and not _same_place(new_path, path):
        raise PermissionError(f"Cannot rename: '{new_name}' already exists")
    os.rename(path, new_path)
    record_undo("rename", f"Rename to {new_name}", old=path, new=new_path)
    return new_path


# ---------------------------------------------------------------------------
# Properties
# ---------------------------------------------------------------------------

TYPE_NAMES = {
    ".pdf": "PDF document", ".docx": "Word document", ".doc": "Word document",
    ".xlsx": "Excel workbook", ".xls": "Excel workbook", ".pptx": "PowerPoint presentation",
    ".txt": "Text file", ".csv": "Spreadsheet (CSV)", ".jpg": "JPEG image", ".jpeg": "JPEG image",
    ".png": "PNG image", ".heic": "HEIC photo", ".gif": "GIF image", ".webp": "WebP image",
    ".mp4": "MP4 video", ".mkv": "MKV video", ".mov": "QuickTime video", ".mp3": "MP3 audio",
    ".zip": "Zip archive", ".7z": "7-Zip archive", ".rar": "RAR archive", ".exe": "Program",
    ".msi": "Installer package", ".lnk": "Shortcut", ".iso": "Disc image",
}


def properties(path: str, time_budget: float = 3.0) -> dict:
    if not os.path.lexists(path):
        raise FileNotFoundError(path)
    st = os.lstat(path)
    attrs = getattr(st, "st_file_attributes", 0)
    is_dir = os.path.isdir(path)
    ext = "" if is_dir else os.path.splitext(path)[1].lower()
    from file_explorer import cloud_state

    info = {
        "name": os.path.basename(path.rstrip("\\/")) or path,
        "path": path,
        "location": os.path.dirname(path.rstrip("\\/")),
        "is_dir": is_dir,
        "type": "Folder" if is_dir else TYPE_NAMES.get(ext, f"{ext[1:].upper()} file" if ext else "File"),
        "size_bytes": 0 if is_dir else st.st_size,
        "created": getattr(st, "st_birthtime", st.st_ctime),
        "modified": st.st_mtime,
        "accessed": st.st_atime,
        "readonly": bool(attrs & 0x1) or not os.access(path, os.W_OK),
        "hidden": bool(attrs & 0x2) or os.path.basename(path).startswith("."),
        "system": bool(attrs & 0x4),
        "compressed": bool(attrs & 0x800),
        "encrypted": bool(attrs & 0x4000),
        "cloud": cloud_state(attrs),
        "protected": check_modifiable(path) is not None,
    }
    if is_dir:
        deadline = time.monotonic() + time_budget
        total = files = folders = 0
        complete = True
        for dirpath, dirs, names in walk(path):
            folders += len(dirs)
            for n in names:
                try:
                    total += os.lstat(os.path.join(dirpath, n)).st_size
                except OSError:
                    pass
            files += len(names)
            if time.monotonic() > deadline:
                complete = False
                break
        info.update(size_bytes=total, files=files, folders=folders, size_complete=complete)
    return info



# ---------------------------------------------------------------------------
# After a crash, power cut or forced quit
# ---------------------------------------------------------------------------

def journal_dir() -> str:
    return os.path.join(safety.app_data_dir(), "transfers")


def _remove_parts(folder: str) -> int:
    """Delete our own half-written "*.adukku-part" files in *folder* (and below)."""
    removed = 0
    if os.path.isfile(folder + PART):
        try:
            os.remove(folder + PART)
            removed += 1
        except OSError:
            pass
    if not os.path.isdir(folder) or fs_safe.is_link(folder):
        return removed
    for dirpath, _dirs, names in walk(folder):
        for n in names:
            if n.endswith(PART):
                try:
                    os.remove(os.path.join(dirpath, n))
                    removed += 1
                except OSError:
                    pass
    return removed


def left_journals() -> list[str]:
    """What copies and moves of an earlier run left. Asked before new ones can start."""
    try:
        return sorted(os.listdir(journal_dir()))
    except OSError:
        return []


def recover_transfers(names: Optional[list[str]] = None) -> dict:
    """Copies and moves that were cut off: remove half-written files and put
    what was done on the Undo list, so Ctrl+Z still works."""
    found = {"jobs": 0, "parts_removed": 0}
    if names is None:
        names = left_journals()
    for name in names:
        path = os.path.join(journal_dir(), name)
        if not name.endswith(".json"):
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        try:
            with open(path, encoding="utf-8") as f:
                j = json.load(f)
        except (OSError, ValueError):
            j = None
        if j:
            found["jobs"] += 1
            current = j.get("current")
            targets = [t for t in ([current] if current else [])]
            targets += j.get("created") or []
            targets += [m[1] for m in j.get("moves") or []]
            for t in targets:
                found["parts_removed"] += _remove_parts(t)
            what = f"{j.get('count', 0)} item{'s' if j.get('count') != 1 else ''} (interrupted)"
            if j.get("mode") == "copy":
                created = list(j.get("created") or [])
                if current and os.path.lexists(current) and current not in created:
                    created.append(current)        # the half-finished copy
                if created:
                    record_undo("copy", f"Copy of {what}", created=created)
            else:
                moves = [tuple(m) for m in j.get("moves") or []]
                if current and os.path.lexists(current) and not any(m[1] == current for m in moves):
                    src_dir = None
                    for p in j.get("paths") or []:
                        if os.path.basename(p.rstrip("\\/")) == os.path.basename(current):
                            src_dir = p
                    if src_dir:
                        moves.append((src_dir, current))
                if moves:
                    record_undo("move", f"Move of {what}", moves=moves)
        try:
            os.remove(path)
        except OSError:
            pass
    return found
