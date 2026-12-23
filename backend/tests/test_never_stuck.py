"""
One stuck drive, folder or job must never stop the rest of Adukku.

The stuck drive here is a folder whose every question (list, look, open) waits
until the test lets go, which is how Windows treats a network drive whose
server has gone.
"""

import builtins
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import drives
import explorer_ops as ops
import main
import scanner
import trash
import unfinished
import work
from helpers import AUTH, write

WINDOW = {**AUTH, work.PATIENT_HEADER: "1"}     # asks the way the window does


@pytest.fixture
def client(db, fake_windows, monkeypatch):
    import content_search.api as cs
    monkeypatch.setattr(cs, "_service", None)
    monkeypatch.setattr(work, "GRACE", 0.15)
    monkeypatch.setattr(work, "GIVE_UP", 30.0)
    monkeypatch.setattr(drives, "SLOW_AFTER", 0.2)
    drives._questions.clear()
    unfinished._found.clear()
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c


@pytest.fixture
def dead(root, monkeypatch):
    """A folder that stands for a drive called DEAD: and never answers."""
    folder = root / "dead"
    write(folder / "photos" / "a.jpg", b"x" * 10)
    write(folder / "film.mp4", b"x" * 10)
    back = threading.Event()
    asked = []
    prefix = str(folder)

    def slow(real):
        def ask(path=".", *args, **kw):
            if not isinstance(path, int) and str(path).startswith(prefix) and not back.is_set():
                asked.append(str(path))
                back.wait(60)
            return real(path, *args, **kw)
        return ask

    for name in ("scandir", "stat", "lstat", "listdir", "readlink"):
        monkeypatch.setattr(os, name, slow(getattr(os, name)))
    monkeypatch.setattr(builtins, "open", slow(builtins.open))
    real_volume = drives.volume_of
    monkeypatch.setattr(drives, "volume_of", lambda p: "DEAD:" if str(p).startswith(prefix) else real_volume(p))
    real_touch = drives._touch
    monkeypatch.setattr(drives, "_touch", lambda v: back.wait(60) if v == "DEAD:" else real_touch(v))
    yield SimpleNamespace(path=folder, back=back, asked=asked)
    back.set()


def quick(client, url, limit=2.0, **kw):
    t = time.perf_counter()
    r = client.get(url, headers=WINDOW, **kw)
    took = time.perf_counter() - t
    assert took < limit, f"{url} took {took:.1f} s"
    return r


def finish(client, r, limit=10.0):
    """What the window does with "still working": ask until there is an answer."""
    end = time.monotonic() + limit
    while r.status_code == 202 and "adukku_work" in r.json():
        assert time.monotonic() < end, "never finished"
        time.sleep(0.05)
        r = client.get("/work/" + r.json()["adukku_work"]["id"], headers=WINDOW)
    return r


def open_dead(client, dead):
    return client.get("/explorer/list", params={"path": str(dead.path / "photos")}, headers=WINDOW)


# -- a drive that says nothing ----------------------------------------------------

def test_sixty_clicks_on_a_dead_drive_leave_everything_else_working(client, dead, fake_windows):
    write(fake_windows.documents / "cv.docx")
    for _ in range(60):             # more than the 40 threads that used to be shared
        r = open_dead(client, dead)
        assert r.status_code == 202
    assert quick(client, "/health", 0.5).json()["status"] == "ok"
    assert quick(client, "/settings").status_code == 200
    r = quick(client, "/explorer/list", params={"path": str(fake_windows.documents)})
    assert [e["name"] for e in finish(client, r).json()["entries"]] == ["cv.docx"]
    assert finish(client, client.get("/home", headers=WINDOW)).status_code == 200
    # and the dead drive took no more than its own few places
    assert len(dead.asked) <= work.LANE_WIDTH


def test_the_window_is_told_which_drive_is_silent(client, dead):
    info = open_dead(client, dead).json()["adukku_work"]
    assert info["label"] == "Opening photos" and info["can_stop"] and not info["changes"]
    time.sleep(0.5)
    info = client.get("/work/" + info["id"], headers=WINDOW).json()["adukku_work"]
    assert info["silent_drives"] == ["DEAD:"]


def test_reading_gives_up_with_a_clear_message(client, dead, monkeypatch):
    monkeypatch.setattr(work, "GIVE_UP", 0.6)
    r = finish(client, open_dead(client, dead))
    assert r.status_code == 504
    assert "Drive DEAD: is not answering" in r.json()["detail"]
    # callers that do not know "still working" get the same instead of waiting for ever
    r = client.get("/explorer/list", params={"path": str(dead.path / "photos")}, headers=AUTH)
    assert r.status_code == 504


def test_stop_ends_it_at_once_and_the_drive_can_come_back(client, dead):
    works = [open_dead(client, dead).json()["adukku_work"]["id"] for _ in range(10)]
    for w in works:
        assert client.post(f"/work/{w}/stop", headers=WINDOW).status_code == 200
        r = client.get(f"/work/{w}", headers=WINDOW)
        assert r.status_code == 499 and r.json()["detail"] == "Stopped"
    dead.back.set()
    time.sleep(0.3)
    r = finish(client, open_dead(client, dead))
    assert [e["name"] for e in r.json()["entries"]] == ["a.jpg"]


def test_a_film_on_a_dead_drive_does_not_stop_the_server(client, dead):
    """This route is "async": looking at the file there used to stop every request."""
    answer = {}
    from auth import sign_path

    def play():
        answer["r"] = client.get(f"/view/stream?{sign_path(str(dead.path / 'film.mp4'))}")
    t = threading.Thread(target=play)
    t.start()
    time.sleep(0.1)
    assert quick(client, "/health", 0.5).status_code == 200
    t.join(8)
    assert not t.is_alive() and answer["r"].status_code == 504


def test_pictures_on_a_dead_drive_end_early(client, dead):
    from auth import sign_path
    url = f"/view/thumb?{sign_path(str(dead.path / 'photos' / 'a.jpg'))}"
    client.get(url)                 # the first one finds out
    t = time.perf_counter()
    assert client.get(url).status_code == 504
    assert time.perf_counter() - t < 1


def test_a_dead_drive_is_listed_as_not_answering(client, dead, monkeypatch):
    part = lambda m: type("P", (), {"mountpoint": m, "device": m, "fstype": "NTFS"})()     # noqa: E731
    monkeypatch.setattr(scanner.psutil, "disk_partitions", lambda all: [part("/"), part(str(dead.path))])
    monkeypatch.setattr(scanner, "_detect_drive_type", lambda m: "Unknown")
    found = {d["path"]: d for d in quick(client, "/drives").json().get("drives") or
             finish(client, client.get("/drives", headers=WINDOW)).json()["drives"]}
    assert found["/"]["total_bytes"] > 0 and "not_answering" not in found["/"]
    assert found[str(dead.path)]["not_answering"] is True
    import organiser.api as oapi
    assert str(dead.path) not in [d["path"] for d in oapi._answering_drives()]


@pytest.mark.skipif(os.name == "nt", reason="making links needs rights on Windows; the build tests a real one")
def test_a_link_to_a_dead_drive_does_not_hold_up_its_folder(client, dead, fake_windows):
    write(fake_windows.documents / "here.txt")
    os.symlink(str(dead.path / "photos"), fake_windows.documents / "to the server")
    r = finish(client, client.get("/explorer/list", params={"path": str(fake_windows.documents)}, headers=WINDOW), 4)
    assert {e["name"] for e in r.json()["entries"]} == {"here.txt", "to the server"}


def test_a_scan_of_a_dead_drive_can_be_stopped_and_others_still_run(client, dead, fake_windows):
    write(fake_windows.documents / "a.txt")
    # Three stuck scans: there used to be room for two scans in all.
    real, scanner.drive_check.each = scanner.drive_check.each, lambda items, ask, wait=0: [True] * len(items)
    try:
        stuck = [scanner.start_scan([str(dead.path)]) for _ in range(3)]
    finally:
        scanner.drive_check.each = real
    sid = client.post("/scan/start", json={"drive_paths": [str(fake_windows.documents)]}, headers=AUTH).json()["session_id"]
    for _ in range(100):
        status = client.get(f"/scan/{sid}/status", headers=AUTH).json()
        if status["status"] != "running":
            break
        time.sleep(0.05)
    assert status["status"] == "complete" and status["files_found"] == 1
    assert client.post(f"/scan/{stuck[0]}/stop", headers=AUTH).json()["stopping"] is True
    assert client.get(f"/scan/{stuck[0]}/status", headers=AUTH).json()["status"] == "stopped"
    dead.back.set()
    time.sleep(0.3)
    assert scanner.get_latest_session_id() == sid       # a stopped scan is never used


# -- long work -------------------------------------------------------------------

def test_long_reading_shows_and_stops(client, fake_windows, monkeypatch):
    for i in range(30):
        write(fake_windows.documents / f"f{i}" / "x.log")
    real = os.scandir

    def slow(path="."):
        time.sleep(0.05)
        return real(path)
    monkeypatch.setattr(os, "scandir", slow)
    r = client.post("/analyzer/run", json={"root_paths": [str(fake_windows.documents)]}, headers=WINDOW)
    w = r.json()["adukku_work"]
    assert r.status_code == 202 and w["label"] == "Taking a deep look"
    client.post(f"/work/{w['id']}/stop", headers=WINDOW)
    time.sleep(0.3)
    assert not [k for k in work.lanes.busy() if "analyzer" in k or k == drives.volume_of(str(fake_windows.documents))]


def test_big_jobs_on_a_drive_do_not_make_a_click_on_it_wait(client, fake_windows, monkeypatch):
    write(fake_windows.documents / "cv.docx")
    over = threading.Event()

    def endless(*a, **kw):
        while not over.is_set():
            work.check("still going")
            time.sleep(0.02)
        return []
    monkeypatch.setattr(main.da, "get_largest_files", endless)
    monkeypatch.setattr(work, "GRACE", 0.3)
    try:
        for _ in range(work.LANE_WIDTH + 4):
            assert client.post("/analyzer/largest-files", headers=WINDOW,
                               json={"root_paths": [str(fake_windows.documents)]}).status_code == 202
        time.sleep(0.4)
        r = quick(client, "/explorer/list", params={"path": str(fake_windows.documents)})
        assert r.status_code == 200 and [e["name"] for e in r.json()["entries"]] == ["cv.docx"]
    finally:
        over.set()


def test_reading_nobody_asks_about_any_more_ends(client, dead, monkeypatch):
    monkeypatch.setattr(work, "FORGOTTEN", 0.2)
    w = open_dead(client, dead).json()["adukku_work"]["id"]
    time.sleep(0.4)
    client.get("/settings", headers=WINDOW)
    assert client.get(f"/work/{w}", headers=WINDOW).status_code == 499


def test_stopping_a_delete_keeps_the_rest_and_says_so(client, fake_windows, fake_bin, monkeypatch):
    files = [write(fake_windows.documents / f"{i}.txt") for i in range(8)]
    real = trash._send_to_trash

    def slow(p):
        time.sleep(0.15)
        real(p)
    monkeypatch.setattr(trash, "_send_to_trash", slow)
    r = client.post("/explorer/delete", json={"paths": [str(f) for f in files]}, headers=WINDOW)
    w = r.json()["adukku_work"]
    assert w["changes"] and w["can_stop"] and w["total"] == 8
    assert client.get("/work", headers=WINDOW).json()["changing"][0]["id"] == w["id"]
    client.post(f"/work/{w['id']}/stop", headers=WINDOW)
    result = finish(client, client.get(f"/work/{w['id']}", headers=WINDOW)).json()
    gone = [f for f in files if not f.exists()]
    assert 0 < len(gone) < 8 and len(result["deleted"]) == len(gone)
    left = 8 - len(gone)
    assert f"Stopped: {left} item" in result["errors"][-1]
    assert not list(unfinished.folder().glob("*.jsonl"))        # it ended properly: nothing to report


def test_work_that_cannot_stop_half_way_says_so(client, fake_windows, monkeypatch):
    monkeypatch.setattr(ops, "undo_last", lambda **kw: time.sleep(0.6) or {"undone": None, "errors": []})
    w = client.post("/explorer/undo", headers=WINDOW).json()["adukku_work"]
    assert not w["can_stop"]
    assert client.post(f"/work/{w['id']}/stop", headers=WINDOW).status_code == 409
    assert finish(client, client.get(f"/work/{w['id']}", headers=WINDOW)).status_code == 200


def test_errors_arrive_the_same_way_late(client, fake_windows, monkeypatch):
    def slow(*a, **k):
        time.sleep(0.4)
        raise FileNotFoundError("Path not found: x")
    monkeypatch.setattr(main.fe, "list_directory", slow)
    r = finish(client, client.get("/explorer/list", params={"path": "x"}, headers=WINDOW))
    assert r.status_code == 404 and r.json()["detail"] == "Path not found: x"


# -- moves to another drive --------------------------------------------------------

def test_stop_in_the_middle_of_a_big_file_leaves_the_original(fake_windows, monkeypatch):
    from organiser import executor
    monkeypatch.setattr(executor, "_same_volume", lambda s, d: False)
    big = write(fake_windows.downloads / "film.mkv", b"z" * (9 << 20))
    w = work.Work("Moving", changes=True)
    seen = []
    real = work.stopping

    def stopping():
        seen.append(1)
        if len(seen) == 3:
            w.stop_asked.set()
        return real()
    monkeypatch.setattr(work, "stopping", stopping)
    with work.doing(w):
        result = main.fe.move_items([str(big)], str(fake_windows.documents))
    assert result["moved"] == [] and "Stopped: 1 item was left as it was" in result["errors"]
    assert big.stat().st_size == 9 << 20
    assert list(fake_windows.documents.iterdir()) == []


# Python itself cannot start on Windows with the made-up Windows folder of fake_windows.
REAL = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR")}

CUT_OFF = """
import os, sys, time
sys.path.insert(0, {backend!r})
import explorer_ops as ops
os.environ.update({fake!r})
ops.CHUNK = 1024
ops.same_volume = lambda s, d: False
real = ops.TransferJob._checkpoint
def slow(self):
    real(self)
    if self.done_bytes > 4000 and self.current == "b.bin":
        print("half", flush=True)
        time.sleep(60)
ops.TransferJob._checkpoint = slow
ops.start_transfer({paths!r}, {dest!r}, "move", wait=True)
"""


def test_a_crash_in_the_middle_of_a_move_is_reported_and_cleaned(client, fake_windows, db, root):
    a = write(fake_windows.downloads / "a.bin", b"a" * 3000)
    b = write(fake_windows.downloads / "b.bin", b"b" * 9000)
    c = write(fake_windows.downloads / "c.bin", b"c" * 10)
    code = CUT_OFF.format(backend=str(Path(main.__file__).parent), paths=[str(a), str(b), str(c)],
                          dest=str(fake_windows.documents), fake={k: os.environ[k] for k in REAL if k in os.environ})
    env = {**os.environ, **REAL, "APP_DATA_DIR": str(db.DB_PATH.parent)}
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, env=env, text=True)
    assert p.stdout.readline().strip() == "half"
    p.kill()
    p.wait()
    half = fake_windows.documents / ("b.bin" + ops.PART)
    assert half.exists() and b.exists() and c.exists() and not a.exists()

    unfinished.recover()
    for _ in range(50):
        if not half.exists():
            break
        time.sleep(0.05)
    told = client.get("/work", headers=WINDOW).json()["cut_off"]
    assert len(told) == 1 and "1 of 3 was finished" in told[0]["message"] and "old place" in told[0]["message"]
    assert not half.exists() and b.stat().st_size == 9000 and (fake_windows.documents / "a.bin").stat().st_size == 3000
    assert client.post(f"/work/cut-off/{told[0]['id']}/dismiss", headers=WINDOW).json()["dismissed"]
    assert client.get("/work", headers=WINDOW).json()["cut_off"] == []
    unfinished._found.clear()
    unfinished.recover()
    assert unfinished.found() == []


def test_a_pulled_disk_ends_the_copy_with_one_message(fake_windows, db, monkeypatch):
    for i in range(300):
        write(fake_windows.downloads / "many" / f"{i}.bin", b"x" * 10)
    gone = fake_windows.c / "gone"
    real = ops.TransferJob._copy_file

    def pulled(self, src, dst):
        if self.done_files == 5:
            raise OSError("The device is not ready")
        real(self, src, dst)
    monkeypatch.setattr(ops.TransferJob, "_copy_file", pulled)
    monkeypatch.setattr(ops.drives, "root_of", lambda v: str(gone))
    job = ops.start_transfer([str(fake_windows.downloads / "many")], str(fake_windows.documents), "copy", wait=True)
    assert job["state"] == "failed" and len(job["errors"]) == 1
    assert "no longer there" in job["errors"][0] and "295 files were not finished" in job["errors"][0]


def test_only_adukkus_own_half_copies_are_removed(fake_windows, db):
    mine = write(fake_windows.documents / "thesis.docx")
    assert unfinished._remove_part(str(mine)) and mine.exists()


# -- so it stays this way -----------------------------------------------------------

ON_THE_LOOP = {"/health", "/work", "/work/{work_id}", "/work/{work_id}/stop", "/work/cut-off/{key}/dismiss",
               "/view/stream"}


def test_every_route_runs_in_a_lane():
    """A new route that skips the lanes could stop the whole app again."""
    routes, waiting = [], list(main.app.routes)
    while waiting:
        r = waiting.pop()
        if isinstance(r, APIRoute):
            routes.append(r)
        else:                       # a router added with include_router
            waiting.extend(getattr(getattr(r, "original_router", r), "routes", []))
    assert len(routes) > 120
    bare = [r.path for r in routes if not getattr(r.endpoint, "_guarded", False) and r.path not in ON_THE_LOOP]
    assert bare == []


def test_many_requests_do_not_leave_threads_behind(client):
    for _ in range(30):
        client.get("/settings", headers=WINDOW)
    before = threading.active_count()
    for _ in range(100):
        client.get("/settings", headers=WINDOW)
    assert threading.active_count() <= before + 2
