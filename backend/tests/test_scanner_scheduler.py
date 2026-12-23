import sys
import time
import types
import xml.etree.ElementTree as ET

import scanner
import scheduler
from helpers import write


def _wait(sid):
    for _ in range(200):
        if scanner.get_scan_status(sid)["status"] != "running":
            return scanner.get_scan_status(sid)
        time.sleep(0.05)
    raise AssertionError("scan did not finish")


def test_scan_skips_protected_trees(fake_windows, db):
    write(fake_windows.windir / "System32" / "kernel32.dll", b"x" * 100)
    write(fake_windows.documents / "a.txt", b"y" * 10)
    sid = scanner.start_scan([str(fake_windows.c)])
    assert _wait(sid)["status"] == "complete"
    paths = [f["path"] for f in scanner.get_top_files(sid, limit=100)]
    assert str(fake_windows.documents / "a.txt") in paths
    assert not any("System32" in p for p in paths)


def test_prune_keeps_latest_sessions(fake_windows, db):
    write(fake_windows.documents / "a.txt")
    ids = [scanner.start_scan([str(fake_windows.documents)]) for _ in range(4)]
    for sid in ids:
        _wait(sid)
    scanner.prune_old_sessions(keep=2)
    conn = db.get_connection()
    remaining = [r[0] for r in conn.execute("SELECT id FROM scan_sessions ORDER BY id")]
    orphan_files = conn.execute(
        "SELECT COUNT(*) FROM files WHERE session_id NOT IN (SELECT id FROM scan_sessions)").fetchone()[0]
    conn.close()
    assert remaining == ids[-2:] and orphan_files == 0


def test_prune_keeps_a_scan_that_finishes_meanwhile(db, monkeypatch):
    """The newest scan was deleted when it finished while an older scan's clean-up was reading."""
    conn = db.get_connection()
    conn.executemany("INSERT INTO scan_sessions(status) VALUES(?)", [("complete",), ("complete",), ("running",)])
    conn.commit()
    conn.close()
    real = db.get_connection

    class FinishesAfterFirstRead:
        def __init__(self):
            self.conn = real()

        def execute(self, sql, *args):
            if not sql.startswith("SELECT"):
                return self.conn.execute(sql, *args)
            rows = self.conn.execute(sql, *args).fetchall()
            other = real()
            other.execute("UPDATE scan_sessions SET status='complete' WHERE id=3")
            other.commit()
            other.close()
            return types.SimpleNamespace(fetchall=lambda: rows)

        def commit(self):
            self.conn.commit()

        def close(self):
            self.conn.close()

    monkeypatch.setattr(scanner, "get_connection", FinishesAfterFirstRead)
    scanner.prune_old_sessions(keep=1)
    conn = real()
    left = [r[0] for r in conn.execute("SELECT id FROM scan_sessions ORDER BY id")]
    conn.close()
    assert left == [2, 3]


def test_interrupted_sessions_are_marked(db):
    conn = db.get_connection()
    conn.execute("INSERT INTO scan_sessions(status) VALUES('running')")
    conn.commit()
    conn.close()
    scanner.mark_interrupted_sessions()
    conn = db.get_connection()
    assert conn.execute("SELECT status FROM scan_sessions").fetchone()[0] == "interrupted"
    conn.close()


def test_task_command_for_frozen_build(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\WSS\resources\backend\main.exe")
    assert scheduler.background_scan_command() == (
        r"C:\Apps\WSS\resources\backend\main.exe", "--background-scan")


def test_task_xml_is_valid(monkeypatch):
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Python & Co\python.exe")
    xml = scheduler.build_task_xml(7)
    tree = ET.fromstring(xml.encode("utf-16"))
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert tree.find(".//t:DaysInterval", ns).text == "7"
    assert tree.find(".//t:Command", ns).text == r"C:\Program Files\Python & Co\python.exe"
    assert tree.find(".//t:Repetition", ns) is None
    assert scheduler.register_windows_task(0)["success"] is False
