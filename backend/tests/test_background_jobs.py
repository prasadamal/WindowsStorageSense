"""
Work that used to hold an API worker: the dashboard's junk scan (now refreshed
in the background, stale-while-revalidate) and app uninstallers (now a
background job with status and cancel).
"""

import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

import main
import uninstaller as un
from helpers import AUTH

PY = f'"{sys.executable}"'


def _wait(cond, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def client(db, fake_windows):
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_dashboard(monkeypatch):
    """Replace the expensive build with a counter; `gate` lets a test hold a
    refresh half-way."""
    state = {"calls": 0, "gate": None}

    def build():
        state["calls"] += 1
        n = state["calls"]
        if state["gate"] is not None:
            state["gate"].wait(10)
        return {"has_data": True, "build": n}

    monkeypatch.setattr(main, "_build_dashboard", build)
    main._cache.invalidate_all()
    yield state
    if state["gate"] is not None:
        state["gate"].set()
    _wait(lambda: not main._dashboard_refreshing.locked())
    main._cache.invalidate_all()


def test_dashboard_is_built_once_then_cached(client, fake_dashboard):
    assert client.get("/dashboard", headers=AUTH).json()["build"] == 1
    assert client.get("/dashboard", headers=AUTH).json()["build"] == 1
    assert fake_dashboard["calls"] == 1


def test_stale_dashboard_returns_at_once_and_refreshes_in_background(client, fake_dashboard, monkeypatch):
    assert client.get("/dashboard", headers=AUTH).json()["build"] == 1
    monkeypatch.setattr(main, "DASHBOARD_TTL", 0)
    gate = fake_dashboard["gate"] = threading.Event()

    t0 = time.monotonic()
    r = client.get("/dashboard", headers=AUTH).json()
    assert r["build"] == 1                          # the old copy, not waiting for the slow build
    assert time.monotonic() - t0 < 2
    # Another request while the refresh runs starts no second refresh.
    assert client.get("/dashboard", headers=AUTH).json()["build"] == 1
    assert _wait(lambda: fake_dashboard["calls"] == 2)
    assert fake_dashboard["calls"] == 2

    gate.set()
    assert _wait(lambda: main._cache.peek("dashboard")[1]["build"] == 2)


def test_refresh_started_before_a_cleanup_does_not_bring_back_old_numbers(client, fake_dashboard, monkeypatch):
    client.get("/dashboard", headers=AUTH)
    monkeypatch.setattr(main, "DASHBOARD_TTL", 0)
    gate = fake_dashboard["gate"] = threading.Event()
    client.get("/dashboard", headers=AUTH)            # starts a background refresh
    assert _wait(lambda: fake_dashboard["calls"] == 2)
    main._cache.invalidate("dashboard")               # e.g. junk was just cleaned
    gate.set()
    assert _wait(lambda: not main._dashboard_refreshing.locked())
    assert main._cache.peek("dashboard") is None      # the stale refresh was dropped


def test_no_scan_yet_is_not_cached(client, fake_dashboard, monkeypatch):
    monkeypatch.setattr(main, "_build_dashboard", lambda: {"has_data": False})
    assert client.get("/dashboard", headers=AUTH).json() == {"has_data": False}
    assert main._cache.peek("dashboard") is None


# ---------------------------------------------------------------------------
# Uninstaller
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=False)
def jobs():
    un._jobs.clear()
    yield
    for job in list(un._jobs.values()):
        job.cancel()
    _wait(lambda: all(j.status != "running" for j in un._jobs.values()))
    un._jobs.clear()


def _finish(job_id, timeout=20):
    assert _wait(lambda: un.uninstall_status(job_id)["status"] != "running", timeout)
    return un.uninstall_status(job_id)


def test_uninstaller_runs_in_background_and_reports(jobs):
    started = un._start_job("Demo", f'{PY} -c "print(\'removed\')"')
    assert started["success"] and started["status"] == "running"
    done = _finish(started["job_id"])
    assert done["status"] == "done" and done["success"] and done["returncode"] == 0
    assert "removed" in done["stdout"]


def test_uninstaller_failure_is_reported(jobs):
    started = un._start_job("Demo", f'{PY} -c "import sys; sys.exit(3)"')
    done = _finish(started["job_id"])
    assert done["status"] == "failed" and done["returncode"] == 3 and not done["success"]


def test_uninstaller_timeout_stops_it(jobs):
    started = un._start_job("Demo", f'{PY} -c "import time; time.sleep(60)"', timeout=0.5)
    done = _finish(started["job_id"])
    assert done["status"] == "timed_out" and done["error"]


def test_only_one_uninstaller_at_a_time_and_cancel(jobs):
    first = un._start_job("Slow", f'{PY} -c "import time; time.sleep(60)"')
    second = un._start_job("Other", f'{PY} -c "print(1)"')
    assert not second["success"] and second["status"] == "busy" and second["job_id"] == first["job_id"]
    t0 = time.monotonic()
    un.cancel_uninstall(first["job_id"])
    done = _finish(first["job_id"], timeout=15)
    assert done["status"] == "cancelled"
    assert time.monotonic() - t0 < 15
    assert un._start_job("Other", f'{PY} -c "print(1)"')["success"]


def test_uninstall_api_start_status_cancel(client, jobs, monkeypatch):
    monkeypatch.setattr(un, "HAS_WINREG", True)
    monkeypatch.setattr(un, "_find_registered_app", lambda name: {
        "name": name, "uninstall_cmd": f'{PY} -c "import time; time.sleep(60)"'} if name == "Demo" else None)
    assert client.post("/apps/uninstall", headers=AUTH, json={"app_name": "Nope"}).json()["success"] is False

    t0 = time.monotonic()
    started = client.post("/apps/uninstall", headers=AUTH, json={"app_name": "Demo"}).json()
    assert time.monotonic() - t0 < 5                   # the request does not wait for the uninstaller
    assert started["success"] and started["status"] == "running"
    job_id = started["job_id"]
    assert client.get(f"/apps/uninstall/{job_id}", headers=AUTH).json()["status"] == "running"
    assert client.post(f"/apps/uninstall/{job_id}/cancel", headers=AUTH).status_code == 200
    assert _wait(lambda: client.get(f"/apps/uninstall/{job_id}", headers=AUTH).json()["status"] == "cancelled", 15)
    assert client.get("/apps/uninstall/unknown", headers=AUTH).status_code == 404
    assert client.post("/apps/uninstall/unknown/cancel", headers=AUTH).status_code == 404
