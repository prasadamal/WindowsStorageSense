"""How long do ordinary calls on a dead network drive hang, and do they stop the rest of the program?"""
import ctypes
import os
import shutil
import sys
import threading
import time

flag, drive = sys.argv[1], sys.argv[2]
k32 = ctypes.WinDLL("kernel32", use_last_error=True)


def first(d):
    with os.scandir(d) as it:
        return sum(1 for _ in it)


def run(name, fn, limit=30, cancel_after=None):
    done = {}
    tid = []

    def go():
        tid.append(threading.get_native_id())
        t = time.perf_counter()
        try:
            r = fn()
            done["r"] = f"answered {str(r)[:60]}"
        except BaseException as e:
            done["r"] = f"{type(e).__name__} {getattr(e, 'winerror', '')}"
        done["t"] = time.perf_counter() - t
    th = threading.Thread(target=go, daemon=True)
    # how long is every other thread stopped (does the call keep Python's lock)?
    worst, t0 = 0, time.perf_counter()
    th.start()
    last = t0
    cancelled = None
    while th.is_alive() and time.perf_counter() - t0 < limit:
        time.sleep(0.005)
        now = time.perf_counter()
        worst = max(worst, now - last)
        last = now
        if cancel_after and cancelled is None and now - t0 > cancel_after:
            h = k32.OpenThread(0x0001, False, tid[0])
            ok = k32.CancelSynchronousIo(h)
            cancelled = f"cancel={ok} err={ctypes.get_last_error()}"
            k32.CloseHandle(h)
    print(f"PROBE {name:34} {done.get('r', 'STILL HANGING')}  after {done.get('t', time.perf_counter() - t0):.1f} s; "
          f"others stopped {worst * 1000:.0f} ms {cancelled or ''}", flush=True)


print("python", sys.version)
run("alive: list", lambda: first(drive + "\\"))
run("alive: disk_usage", lambda: shutil.disk_usage(drive + "\\").free)
time.sleep(12)          # let Windows forget what it remembered about the folder
open(flag, "w").close()
import psutil
T = drive + "\\"
which = sys.argv[3] if len(sys.argv) > 3 else "a"
if which == "a":
    run("disk_usage, cancelled at 4 s", lambda: shutil.disk_usage(T).free, 20, 4)
    run("scandir, cancelled at 4 s", lambda: first(T + "photos"), 20, 4)
    run("exists, cancelled at 4 s", lambda: os.path.exists(T + "photos\\a1.txt"), 20, 4)
    run("realpath, cancelled at 4 s", lambda: os.path.realpath(T + "photos\\a2.txt"), 20, 4)
    run("open+read, cancelled at 4 s", lambda: open(T + "photos\\a3.txt", "rb").read(), 20, 4)
    run("psutil partitions", lambda: psutil.disk_partitions(all=False))
    run("psutil usage, cancelled at 4 s", lambda: psutil.disk_usage(T), 20, 4)
    run("GetVolumeInformation", lambda: ctypes.windll.kernel32.GetVolumeInformationW(T, None, 0, None, None, None, None, 0), 20, 4)
    run("scandir on C: + stat of link", lambda: [e.stat() for e in os.scandir(r"C:\links")], 20, 4)
else:
    run("scandir, left alone", lambda: first(T + "photos"), 150)
    run("scandir, again", lambda: first(T + "photos"), 90)
os._exit(0)
