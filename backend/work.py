"""
Keeps Adukku answering, whatever one request is stuck on.

Before this, every plain route shared 40 threads. A dead network drive keeps a
thread waiting for a minute or more, so 40 clicks on one were enough to stop
the whole app, "Settings" and "Is it alive?" included. Now:

* Every request runs on a thread of its own, in a lane for the drive it is
  about. A lane holds a few stuck ones at a time; the rest of that lane queue,
  and other lanes never notice. Long work that is getting on takes no place.
* A request that takes longer than a second is answered at once with "still
  working" and an id. The window asks how it is going, shows it, and can stop
  it. No connection is held open meanwhile (Chromium allows only six).
* Reading can always be stopped. Work that changes files stops between two
  files, never in the middle of one, and says what was left.
* When a drive says nothing for GIVE_UP seconds, reading from it ends with a
  plain message.

Functions that loop over files call ``check()`` as they go. Outside a request
(tests, the background scan) it does nothing.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import itertools
import json
import logging
import os
import queue
import stat
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.routing import APIRoute
from pydantic import BaseModel
from starlette.responses import JSONResponse, Response

import drives
import unfinished

log = logging.getLogger("storageSense.work")

PATIENT_HEADER = "X-Adukku-Work"    # sent by the window: it understands "still working"
GRACE = 1.0                         # answer "still working" after this many seconds
GIVE_UP = 30.0                      # reading from a drive that says nothing this long is ended
FORGOTTEN = 60.0                    # reading that nobody has asked about this long is ended
KEEP_RESULT = 300.0                 # an answer nobody has collected yet
KEEP_DELIVERED = 20.0               # ... and one that was
LANE_WIDTH = 6
ANY_DRIVE_WIDTH = 12                # lanes that are about no drive in particular (settings, status...)

patient: contextvars.ContextVar[bool] = contextvars.ContextVar("patient", default=False)
_here = threading.local()


class Stopped(BaseException):
    """Reading was stopped. Not an Exception, so "skip this file" handlers do not swallow it."""


class Cancelled(Exception):
    """Work that changes files was asked to stop in the middle of a copy; the copy was undone."""


# ---------------------------------------------------------------------------
# What a piece of work is
# ---------------------------------------------------------------------------

_ids = itertools.count(1)


class Work:
    def __init__(self, label: str = "Working", changes: bool = False, can_stop: bool = True,
                 volumes: tuple[str, ...] = (), lane: str = "", width: int = ANY_DRIVE_WIDTH):
        self.id = f"{os.getpid():x}-{next(_ids)}"
        self.label, self.changes, self.can_stop = label, changes, can_stop
        self.volumes, self.lane, self.width = volumes, lane, width
        self.created = self.beat = self.asked_about = time.monotonic()
        self.started: Optional[float] = None
        self.finished: Optional[float] = None
        self.stop_asked = threading.Event()
        self.over = threading.Event()       # there is an answer (the thread may still be stuck)
        self.done_items = 0
        self.total: Optional[int] = None
        self.current = ""
        self.note: Optional[unfinished.Note] = None
        self.result: Any = None
        self.error: Optional[BaseException] = None
        self.thread_id: Optional[int] = None
        self.thread_ended = False
        self.delivered: Optional[float] = None
        self._listeners: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    # -- the answer --------------------------------------------------------
    def settle(self, result: Any = None, error: Optional[BaseException] = None) -> bool:
        """First answer wins: a late result of something already given up on is dropped."""
        with self._lock:
            if self.over.is_set():
                return False
            self.result, self.error = result, error
            self.finished = time.monotonic()
            self.over.set()
            listeners, self._listeners = self._listeners, []
        for tell in listeners:
            tell()
        return True

    def when_over(self, tell: Callable[[], None]) -> None:
        with self._lock:
            if not self.over.is_set():
                self._listeners.append(tell)
                return
        tell()

    def answer(self) -> Any:
        if self.error is not None:
            raise self.error
        return self.result

    # -- how it is going ---------------------------------------------------
    def getting_on(self) -> bool:
        """Long work that shows life: it is not stuck on its drive."""
        now = time.monotonic()
        return self.started is not None and now - self.started > GRACE and now - self.beat < GRACE

    @property
    def state(self) -> str:
        if self.over.is_set():
            return "done"
        if self.stop_asked.is_set():
            return "stopping"
        return "running" if self.started else "waiting"

    def silent_drives(self) -> list[str]:
        """The drives this is about that are not answering. Only asked once it is slow."""
        if self.over.is_set() or time.monotonic() - self.beat < GRACE:
            return []
        return drives.not_answering(self.volumes)

    def public(self) -> dict:
        now = time.monotonic()
        return {"id": self.id, "label": self.label, "state": self.state, "changes": self.changes,
                "can_stop": self.can_stop, "seconds": round((self.finished or now) - self.created, 1),
                "done": self.done_items, "total": self.total, "current": self.current,
                "silent_drives": self.silent_drives()}

    def stop(self) -> None:
        self.stop_asked.set()
        if self.changes:
            return                          # it ends between two files and gives its own answer
        self.settle(error=HTTPException(499, "Stopped"))
        self._free_thread()

    def give_up(self, message: str) -> None:
        self.stop_asked.set()
        if self.settle(error=HTTPException(504, message)):
            log.warning("gave up on %s after %.0f s: %s", self.label, time.monotonic() - self.created, message)
        self._free_thread()

    def _free_thread(self) -> None:
        """Get a thread that is stuck on a drive back. Reading only."""
        if not self.volumes or self.thread_id is None or self.changes:
            return

        def pull():
            for _ in range(20):
                time.sleep(0.5)
                with self._lock:            # so the thread cannot move on to other work in between
                    if self.thread_ended:
                        return
                    drives.cancel_io(self.thread_id)
        threading.Thread(target=pull, name="free-thread", daemon=True).start()


# ---------------------------------------------------------------------------
# Used by the code that does the work
# ---------------------------------------------------------------------------

def current() -> Optional[Work]:
    return getattr(_here, "work", None)


def check(item: str = "") -> None:
    """Call this in every loop over files: shows life, and ends reading that was stopped."""
    w = current()
    if w is None:
        return
    w.beat = time.monotonic()
    if item:
        w.current = item
    if w.stop_asked.is_set() and not w.changes:
        raise Stopped()


def stopping() -> bool:
    """For loops that change files: True once the person pressed Stop. Look between two files."""
    w = current()
    if w is None:
        return False
    w.beat = time.monotonic()
    return w.stop_asked.is_set()


def expect(total: int) -> None:
    w = current()
    if w is not None:
        w.total = (w.total or 0) + total
        if w.note is not None:
            w.note.expect(w.total)


def item_done() -> None:
    w = current()
    if w is not None:
        w.beat = time.monotonic()
        w.done_items += 1
        if w.note is not None:
            w.note.item()


def part(path: str) -> None:
    """A half-written copy is about to be made under this name."""
    w = current()
    if w is not None and w.note is not None:
        w.note.part(path)


def left_message(left: int) -> str:
    return f"Stopped: {left} item{'s were' if left != 1 else ' was'} left as {'they were' if left != 1 else 'it was'}"


class doing:
    """Marks this thread as doing *work* (used by the longer background jobs)."""

    def __init__(self, work: Optional[Work]):
        self.work = work

    def __enter__(self) -> Optional[Work]:
        self.before = current()
        _here.work = self.work
        return self.work

    def __exit__(self, *exc) -> None:
        _here.work = self.before


def walk(top, **kw) -> Iterator[tuple[str, list[str], list[str]]]:
    """os.walk that can be stopped."""
    for step in os.walk(top, **kw):
        check(step[0])
        yield step


def is_junction(entry: os.DirEntry) -> bool:
    try:
        return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == 0xA0000003
    except OSError:
        return False


def everything_under(root) -> Iterator[Path]:
    """Every file and folder below *root*. Can be stopped; skips folders it may
    not read; does not go into links or junctions, which can loop."""
    waiting = [str(root)]
    while waiting:
        folder = waiting.pop()
        check(folder)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        below = []
        for i, entry in enumerate(entries):
            if i % 200 == 199:
                check()
            yield Path(entry.path)
            try:
                if entry.is_dir(follow_symlinks=False) and not is_junction(entry):
                    below.append(entry.path)
            except OSError:
                continue
        waiting.extend(reversed(below))


def regular_file(path: Path) -> Optional[os.stat_result]:
    """The details of a real file, or None. Never asks about what a link points to."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return st if stat.S_ISREG(st.st_mode) else None


# ---------------------------------------------------------------------------
# Lanes
# ---------------------------------------------------------------------------

KEEP_THREADS = 40               # idle threads kept for the next request

# Called on a thread that is about to end, to close what it kept open.
thread_ending: list[Callable[[], None]] = []


class _Threads:
    """Threads that take one job after another. There is always one free: when
    every one is busy or stuck, another is started."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle: list[queue.SimpleQueue] = []

    def run(self, job: Callable[[], None]) -> None:
        with self._lock:
            box = self._idle.pop() if self._idle else None
        if box is None:
            box = queue.SimpleQueue()
            threading.Thread(target=self._loop, args=(box,), name="work", daemon=True).start()
        box.put(job)

    def _loop(self, box: queue.SimpleQueue) -> None:
        while True:
            box.get()()
            with self._lock:
                if len(self._idle) < KEEP_THREADS:
                    self._idle.append(box)
                    continue
            for close in thread_ending:
                try:
                    close()
                except Exception:       # noqa: BLE001
                    pass
            return


threads = _Threads()


class _Lanes:
    """A few at a time per drive, so a stuck one cannot collect threads without end.

    Long work that is getting on (a search through the whole disk) does not take
    a place: only what is stuck, or has just begun, does. So a few big jobs on a
    drive never make a click on the same drive wait."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: dict[str, set[Work]] = {}
        self._queue: dict[str, list[tuple[Work, Callable[[], Any]]]] = {}
        self._asking: set[str] = set()

    def add(self, w: Work, run: Callable[[], Any]) -> None:
        with self._lock:
            self._queue.setdefault(w.lane, []).append((w, run))
        self.push(w.lane)
        with self._lock:
            if not w.volumes or w.lane not in self._queue or w.lane in self._asking:
                return
            self._asking.add(w.lane)
        threads.run(lambda: self._ask(w))

    def _ask(self, w: Work) -> None:
        """The lane is full. If its drives answer, nothing in it is stuck: let the queue go on."""
        fine = all(drives.answers(v, GRACE) for v in w.volumes)
        with self._lock:
            self._asking.discard(w.lane)
        self.push(w.lane, fine)

    def push(self, lane: str, fine: bool = False) -> None:
        """Start everything in the queue there is a place for."""
        while True:
            with self._lock:
                following = self._next(lane, fine)
            if following is None:
                return
            threads.run(functools.partial(self._lane, *following))

    def _next(self, lane: str, fine: bool = False) -> Optional[tuple[Work, Callable[[], Any]]]:
        """Take the next one from the queue, if there is a place. Called with the lock held."""
        line, running = self._queue.get(lane, []), self._running.get(lane, set())
        while line and line[0][0].over.is_set():                # stopped while it waited
            line.pop(0)
        if not line:
            self._queue.pop(lane, None)
            return None
        width = line[0][0].width
        if len(running) >= 4 * width:
            return None
        if not fine and sum(not r.getting_on() for r in running) >= width:
            return None
        self._running.setdefault(lane, set()).add(line[0][0])
        return line.pop(0)

    def _lane(self, w: Work, run: Callable[[], Any]) -> None:
        lane = w.lane
        while True:
            self._do(w, run)
            with self._lock:
                self._running[lane].discard(w)
                following = self._next(lane)
                if following is None:
                    if not self._running[lane]:
                        del self._running[lane]
                    return
            w, run = following

    @staticmethod
    def _do(w: Work, run: Callable[[], Any]) -> None:
        w.thread_id = threading.get_native_id()
        w.started = w.beat = time.monotonic()
        _here.work = w
        try:
            w.settle(result=run())
        except Stopped:
            w.settle(error=HTTPException(499, "Stopped"))
        except BaseException as exc:        # noqa: BLE001 - handed to whoever asked
            w.settle(error=exc if isinstance(exc, Exception) else RuntimeError(str(exc)))
        finally:
            _here.work = None
            with w._lock:
                w.thread_ended = True
            if w.note is not None:
                w.note.close()

    def busy(self) -> dict[str, int]:
        with self._lock:
            return {lane: len(running) for lane, running in self._running.items()}


lanes = _Lanes()
_registry: dict[str, Work] = {}
_registry_lock = threading.Lock()


def _keep(w: Work) -> None:
    with _registry_lock:
        _registry[w.id] = w


def tidy() -> None:
    """End reading nobody asks about any more (the page was closed); forget old results."""
    now = time.monotonic()
    with _registry_lock:
        works = list(_registry.values())
        for w in works:
            if (w.finished is not None and now - w.finished > KEEP_RESULT) or (
                    w.delivered is not None and now - w.delivered > KEEP_DELIVERED):
                _registry.pop(w.id, None)
    for w in works:
        if not w.changes and not w.over.is_set() and now - w.asked_about > FORGOTTEN:
            w.stop()


def _drive_name(volume: str) -> str:
    return volume if volume.startswith("\\\\") or volume == "/" else f"Drive {volume}"


def _overdue(w: Work, limit: float) -> Optional[str]:
    """The message to give up with, or None to go on waiting."""
    if w.changes or w.over.is_set() or time.monotonic() - w.beat < limit:
        return None
    silent = [v for v in w.volumes if drives.silent_for(v) >= drives.SLOW_AFTER]
    if not silent:
        return None
    return (f"{_drive_name(silent[0])} is not answering. It may be asleep, unplugged or off the network. "
            "Everything else keeps working. Try again when it is back.")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

_PATH_NAMES = frozenset({
    "p", "path", "paths", "root_path", "root_paths", "scan_paths", "drive_paths", "parent_path", "destination",
    "dest", "dest_folder", "source", "file_path", "file_paths", "archive_path", "install_location", "folders", "add",
})


def _values(kwargs: dict) -> dict:
    out = {}
    for key, value in kwargs.items():
        if isinstance(value, BaseModel):
            out.update({k: getattr(value, k) for k in type(value).model_fields})
        else:
            out[key] = value
    return out


def volumes_in(values: dict) -> tuple[str, ...]:
    found: dict[str, None] = {}
    for key, value in values.items():
        if key not in _PATH_NAMES or not value:
            continue
        for p in ([value] if isinstance(value, str) else value if isinstance(value, (list, tuple)) else []):
            if isinstance(p, str) and os.path.isabs(p):
                found.setdefault(drives.volume_of(p))
    return tuple(sorted(found))


def reads(label: str = "Working"):
    """For a POST route that only looks at things. GET routes are taken to only look."""
    def mark(fn):
        fn._work = {"label": label, "changes": False, "can_stop": True}
        return fn
    return mark


def changes(label: str, can_stop: bool = False, safe: str = ""):
    """For a route that changes files. ``can_stop``: its loop looks at ``stopping()``.
    ``safe``: what the person can rely on if it is cut off."""
    def mark(fn):
        fn._work = {"label": label, "changes": True, "can_stop": can_stop, "safe": safe}
        return fn
    return mark


def quick(fn):
    """Answered straight away on the server's own loop: must not touch any drive or lock."""
    fn._work = {"quick": True}
    return fn


class _Blank(dict):
    def __missing__(self, key):
        return ""


def _label(text: str, values: dict) -> str:
    if "{" not in text:
        return text
    shown = {k: os.path.basename(str(v).rstrip("\\/")) or str(v) for k, v in values.items() if isinstance(v, str)}
    return text.format_map(_Blank(shown)).strip()


def _as_response(result: Any) -> Any:
    """Turn the answer into text here, on the work's thread. A big one would hold up the loop."""
    if isinstance(result, Response):
        return result
    try:
        body = json.dumps(result, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        body = json.dumps(jsonable_encoder(result), separators=(",", ":"))
    return Response(body, media_type="application/json")


def _make(fn: Callable, path: str, method: str, values: dict, media: bool) -> Work:
    how = getattr(fn, "_work", None) or {"label": "Working", "changes": method != "GET", "can_stop": method == "GET"}
    volumes = volumes_in(values)
    is_change = how["changes"] and not values.get("dry_run")
    lane = "+".join(volumes) or path
    lane += " (pictures)" if media else ""
    w = Work(_label(how["label"], values), is_change, how["can_stop"] or not is_change, volumes, lane,
             LANE_WIDTH if volumes else ANY_DRIVE_WIDTH)
    if is_change and "safe" in how:
        w.note = unfinished.Note(w.label, safe=how["safe"])
    return w


async def _wait(w: Work, seconds: float) -> bool:
    if w.over.is_set():
        return True
    loop, over = asyncio.get_running_loop(), asyncio.Event()

    def tell():
        try:
            loop.call_soon_threadsafe(over.set)
        except RuntimeError:                # the server is closing
            pass
    w.when_over(tell)
    try:
        await asyncio.wait_for(over.wait(), seconds)
    except asyncio.TimeoutError:
        pass
    return w.over.is_set()


async def carry_out(w: Work, run: Callable[[], Any], media: bool = False) -> Any:
    tidy()
    lanes.add(w, run)
    if media:
        # <img> cannot show "still working", so a drive that is stuck ends it early
        # (at once when the drive is already known to be stuck).
        while not await _wait(w, GRACE):
            lanes.push(w.lane)
            late = _overdue(w, 0)
            if late:
                w.give_up(late)
        return w.answer()
    if patient.get():
        if not await _wait(w, GRACE):
            lanes.push(w.lane)
            _keep(w)
            return JSONResponse({"adukku_work": w.public()}, status_code=202)
        return w.answer()
    while not await _wait(w, 1.0):          # other callers simply wait, but not for a dead drive
        lanes.push(w.lane)
        w.asked_about = time.monotonic()
        late = _overdue(w, GIVE_UP)
        if late:
            w.give_up(late)
    return w.answer()


async def call(fn: Callable, *args, label: str = "Working", path: str = "", media: bool = False) -> Any:
    """Run a blocking function from an ``async`` route without stopping the loop."""
    volumes = (drives.volume_of(path),) if path else ()
    w = Work(label, volumes=volumes, lane=("+".join(volumes) or label) + (" (pictures)" if media else ""),
             width=LANE_WIDTH)
    lanes.add(w, lambda: fn(*args))
    while not await _wait(w, 1.0):
        lanes.push(w.lane)
        late = _overdue(w, 0 if media else GIVE_UP)
        if late:
            w.give_up(late)
    return w.answer()


def _guard(fn: Callable, path: str, method: str) -> Callable:
    if inspect.iscoroutinefunction(fn) or getattr(fn, "_guarded", False):
        return fn
    if getattr(fn, "_work", {}).get("quick"):
        async def straight(*args, **kwargs):
            return fn(*args, **kwargs)
        return functools.wraps(fn)(straight)
    media = method == "GET" and path.startswith("/view/")

    async def guarded(**kwargs):
        w = _make(fn, path, method, _values(kwargs), media and not patient.get())
        return await carry_out(w, lambda: _as_response(fn(**kwargs)), media and not patient.get())

    functools.update_wrapper(guarded, fn)
    guarded._guarded = True
    return guarded


class WorkRoute(APIRoute):
    """Every plain (non-async) endpoint of a router with this class runs as described above."""

    def __init__(self, path: str, endpoint: Callable, **kw):
        methods = kw.get("methods") or ["GET"]
        super().__init__(path, _guard(endpoint, path, sorted(methods)[0]), **kw)


# ---------------------------------------------------------------------------
# How is it going / stop / what was cut off
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/work")

# Longer jobs that keep their own progress say here whether they are changing files.
background_jobs: list[Callable[[], list[str]]] = []
# ...and how to stop them after the file they are at.
background_stops: list[Callable[[], None]] = []


@router.get("")
async def overview():
    """What is changing files right now, and what an earlier run was cut off in."""
    tidy()
    with _registry_lock:
        running = [w.public() for w in _registry.values() if w.changes and not w.over.is_set()]
    jobs = [label for ask in background_jobs for label in ask()]
    return {"changing": running, "jobs": jobs, "cut_off": unfinished.found()}


@router.get("/{work_id}")
async def progress(work_id: str):
    with _registry_lock:
        w = _registry.get(work_id)
    if w is None:
        raise HTTPException(410, "This was interrupted. Please try again.")
    w.asked_about = time.monotonic()
    late = _overdue(w, GIVE_UP)
    if late:
        w.give_up(late)
    if not w.over.is_set():
        lanes.push(w.lane)                  # what ran when this one queued may be getting on by now
        return JSONResponse({"adukku_work": w.public()}, status_code=202)
    w.delivered = time.monotonic()
    return w.answer()


@router.post("/{work_id}/stop")
async def stop(work_id: str):
    with _registry_lock:
        w = _registry.get(work_id)
    if w is None:
        raise HTTPException(404, "This is no longer running")
    if not w.can_stop:
        raise HTTPException(409, "This cannot be stopped part-way")
    w.stop()
    return {"stopping": True}


@router.post("/stop-all")
async def stop_all():
    """Before quitting: everything that changes files ends after the file it is at."""
    with _registry_lock:
        going = [w for w in _registry.values() if w.changes and w.can_stop and not w.over.is_set()]
    for w in going:
        w.stop()
    for stop_job in background_stops:
        stop_job()
    return {"stopping": True}


@router.post("/cut-off/{key}/dismiss")
async def dismiss(key: str):
    return {"dismissed": unfinished.dismiss(key)}
