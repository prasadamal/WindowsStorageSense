r"""
Is a drive answering?

A network drive whose server is gone, a sleeping USB disk or a card reader with
a bad card does not fail: Windows keeps the caller waiting, for a minute or
more, and a waiting thread cannot be ended. So nothing here ever waits on a
drive itself. A question is put to the drive on a thread of its own, one per
drive at a time, and everyone else looks at how that is going.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from typing import Callable, Iterable, Optional, TypeVar

SLOW_AFTER = 3.0        # a drive that takes longer than this to say anything is "not answering"
FRESH = 5.0             # an answer this recent is not asked for again

T = TypeVar("T")


def volume_of(path: str) -> str:
    r"""'Z:' or '\\server\share' for a Windows path, '/' for any other."""
    drive = os.path.splitdrive(str(path).replace("/", "\\") if os.name == "nt" else str(path))[0]
    if drive.startswith("\\\\?\\UNC\\"):
        drive = "\\\\" + drive[8:]
    elif drive.startswith("\\\\?\\"):
        drive = drive[4:]
    return (drive if drive.startswith("\\\\") else drive.upper()) or "/"


def root_of(volume: str) -> str:
    return volume if volume.endswith(("\\", "/")) else volume + "\\"


def _touch(volume: str) -> None:
    """Something small the drive itself has to answer, not Windows' memory of it."""
    root = root_of(volume)
    shutil.disk_usage(root)
    with os.scandir(root) as it:
        next(it, None)


class Asked:
    """One question put on its own thread: look at ``done``, or wait a moment for it."""

    def __init__(self, ask: Callable[[], None]):
        self._over = threading.Event()

        def run():
            try:
                ask()
            except Exception:
                pass
            finally:
                self._over.set()
        threading.Thread(target=run, name="asked", daemon=True).start()

    @property
    def done(self) -> bool:
        return self._over.is_set()

    def wait(self, seconds: float) -> bool:
        return self._over.wait(seconds)


class _Question:
    def __init__(self, volume: str):
        self.asked = time.monotonic()
        self.answered: Optional[float] = None
        self.done = threading.Event()
        threading.Thread(target=self._ask, args=(volume,), name=f"ask-{volume}", daemon=True).start()

    def _ask(self, volume: str) -> None:
        try:
            _touch(volume)
        except Exception:       # "not ready", "no access", "not there": an answer all the same
            pass
        self.answered = time.monotonic()
        self.done.set()


_questions: dict[str, _Question] = {}
_lock = threading.Lock()


def _question(volume: str) -> _Question:
    with _lock:
        q = _questions.get(volume)
        if q is None or (q.answered is not None and time.monotonic() - q.answered > FRESH):
            q = _questions[volume] = _Question(volume)
        return q


def silent_for(volume: str) -> float:
    """Seconds the drive has left a question unanswered. Asks one if needed. Never waits."""
    q = _question(volume)
    return 0.0 if q.done.is_set() else time.monotonic() - q.asked


def not_answering(volumes: Iterable[str]) -> list[str]:
    return [v for v in volumes if silent_for(v) >= SLOW_AFTER]


def answers(volume: str, wait: float = SLOW_AFTER) -> bool:
    """Wait a moment for the drive. At once when it answered just now or is known to be stuck."""
    q = _question(volume)
    left = q.asked + wait - time.monotonic()
    return q.done.wait(max(0.0, left)) if left > 0 else q.done.is_set()


def each(items: list, ask: Callable[[object], T], wait: float = SLOW_AFTER) -> list[Optional[T]]:
    """ask(item) for every item at the same time; None for the ones that take
    longer than *wait* or fail. The slow ones are left behind on their own thread."""
    out: list[Optional[T]] = [None] * len(items)
    late = threading.Event()

    def one(i: int) -> None:
        try:
            value = ask(items[i])
        except Exception:
            return
        if not late.is_set():
            out[i] = value

    threads = [threading.Thread(target=one, args=(i,), name="ask-each", daemon=True) for i in range(len(items))]
    for t in threads:
        t.start()
    end = time.monotonic() + wait
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    late.set()
    return list(out)


def cancel_io(thread_id: Optional[int]) -> bool:
    """Ask Windows to give up the read or write a thread is stuck in. True when it was in one."""
    if os.name != "nt" or not thread_id:
        return False
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenThread.restype = ctypes.c_void_p
    handle = k32.OpenThread(0x0001, False, thread_id)       # THREAD_TERMINATE is what the call below needs
    if not handle:
        return False
    try:
        return bool(k32.CancelSynchronousIo(ctypes.c_void_p(handle)))
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))
