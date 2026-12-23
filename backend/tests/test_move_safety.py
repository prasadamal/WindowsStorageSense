"""Moving folders between drives never half-deletes an original, and runs that
were cut off (crash, power cut, forced quit) are repaired on the next start."""

import json
import os
import shutil
import stat
import threading
import time

import pytest

import database
import explorer_ops as ops
import fs_safe
from helpers import AUTH, write
from organiser import executor


REAL_REMOVE = fs_safe.remove_file


@pytest.fixture
def run(db):
    r = executor.Runner(database.get_connection)
    yield r
    r.wait(10)


def busy(monkeypatch, *names):
    """Pretend these files are open in another program."""
    real = fs_safe.remove_file

    def remove(path):
        if os.path.basename(path) in names:
            raise PermissionError(f"{path}: used by another process")
        real(path)
    monkeypatch.setattr(fs_safe, "remove_file", remove)


# -- fs_safe -----------------------------------------------------------------

def test_remove_verified_tree_reports_what_is_left(root, monkeypatch):
    src, copy = root / "src", root / "copy"
    for base in (src, copy):
        write(base / "a.txt", b"a")
        write(base / "sub" / "b.txt", b"b")
        write(base / "sub" / "locked.db", b"l")
    write(src / "different.txt", b"x")
    write(copy / "different.txt", b"y")
    busy(monkeypatch, "locked.db")
    left = fs_safe.remove_verified_tree(str(src), str(copy))
    assert sorted(os.path.basename(p) for p in left) == ["different.txt", "locked.db"]
    assert not (src / "a.txt").exists() and not (src / "sub" / "b.txt").exists()
    assert (src / "sub" / "locked.db").exists() and (src / "different.txt").exists()


def test_read_only_files_are_removed(root):
    src = root / "ro"
    f = write(src / "pack" / "objects.idx", b"git")
    os.chmod(f, stat.S_IREAD)
    copy = root / "ro2"
    write(copy / "pack" / "objects.idx", b"git")
    assert fs_safe.remove_verified_tree(str(src), str(copy)) == []
    assert not src.exists()


def test_merge_back_never_replaces(root):
    original, copy = root / "o", root / "c"
    write(original / "kept.txt", b"same")
    write(original / "mine.txt", b"new version")
    write(copy / "kept.txt", b"same")
    write(copy / "mine.txt", b"old version")
    write(copy / "gone.txt", b"g")
    problems = fs_safe.merge_back(str(copy), str(original))
    assert (original / "gone.txt").read_bytes() == b"g"
    assert (original / "mine.txt").read_bytes() == b"new version"
    assert len(problems) == 1 and "mine.txt" in problems[0]
    assert (copy / "mine.txt").exists() and not (copy / "kept.txt").exists()


# -- organiser: cross-drive folder move with something in use -----------------

def test_partial_folder_move_is_reported_and_undone(run, fake_windows, root, monkeypatch):
    monkeypatch.setattr(executor, "_same_volume", lambda s, d: False)
    src = fake_windows.documents / "Project"
    write(src / "a.txt", b"a")
    write(src / "data" / "open.pst", b"mail")
    dst = root / "E" / "My Files" / "Documents" / "Project"
    busy(monkeypatch, "open.pst")
    run_id = run.start([{"action": "move", "src": str(src), "dst": str(dst), "size": 5, "mtime": None,
                         "unit": True, "source_root": str(fake_windows.documents)}], {})
    run.wait(10)
    assert run.state["partial"] == 1 and "stayed in the original folder" in run.state["errors"][0]
    assert (dst / "a.txt").exists() and (dst / "data" / "open.pst").exists()
    assert (src / "data" / "open.pst").exists() and not (src / "a.txt").exists()
    monkeypatch.setattr(fs_safe, "remove_file", REAL_REMOVE)   # the file is closed now
    run.undo(run_id)
    run.wait(10)
    assert (src / "a.txt").read_bytes() == b"a" and (src / "data" / "open.pst").exists()
    assert not dst.exists() or not any(dst.rglob("*.txt"))


def test_file_copied_but_original_in_use_is_undone(run, fake_windows, root, monkeypatch):
    monkeypatch.setattr(executor, "_same_volume", lambda s, d: False)
    src = write(fake_windows.documents / "open.docx", b"doc")
    dst = root / "E" / "open.docx"
    busy(monkeypatch, "open.docx")
    st = os.stat(src)
    run_id = run.start([{"action": "move", "src": str(src), "dst": str(dst), "size": st.st_size,
                         "mtime": st.st_mtime, "unit": False}], {})
    run.wait(10)
    assert run.state["kept_both"] == 1 and src.exists() and dst.exists()
    monkeypatch.setattr(fs_safe, "remove_file", REAL_REMOVE)
    run.undo(run_id)
    run.wait(10)
    assert src.exists() and not dst.exists()       # the extra copy is gone, nothing replaced


# -- interrupted runs -----------------------------------------------------------

def test_interrupted_organise_run_is_repaired(db, fake_windows, root):
    conn = database.get_connection()
    executor.ensure_tables(conn)
    d = fake_windows.documents
    moved_src, moved_dst = d / "moved.txt", root / "E" / "moved.txt"
    write(moved_dst, b"m")                                   # finished just before the crash
    half_src, half_dst = write(d / "half.txt", b"h"), root / "E" / "half.txt"
    write(root / "E" / ("half.txt" + executor.PART), b"h")   # copy was being written
    todo = write(d / "todo.txt", b"t")
    rid = conn.execute("INSERT INTO organiser_runs(created, status) VALUES (1, 'running')").lastrowid
    rows = [(rid, 0, "move", str(moved_src), str(moved_dst), 1, None, 0, str(d), "running"),
            (rid, 1, "move", str(half_src), str(half_dst), 1, None, 0, str(d), "running"),
            (rid, 2, "move", str(todo), str(root / "E" / "todo.txt"), 1, None, 0, str(d), "pending")]
    conn.executemany("""INSERT INTO organiser_ops(run_id, seq, action, src, dst, size, mtime, unit, source_root, status)
                        VALUES (?,?,?,?,?,?,?,?,?,?)""", rows)
    conn.commit()
    conn.close()

    conn = database.get_connection()
    assert executor.mark_interrupted(conn) == [rid]
    conn.close()
    executor.repair(database.get_connection, [rid])
    conn = database.get_connection()
    st = dict(conn.execute("SELECT seq, status FROM organiser_ops WHERE run_id=?", (rid,)).fetchall())
    run_status = conn.execute("SELECT status FROM organiser_runs WHERE id=?", (rid,)).fetchone()[0]
    conn.close()
    assert st == {0: "done", 1: "failed", 2: "skipped"} and run_status == "interrupted"
    assert not (root / "E" / ("half.txt" + executor.PART)).exists() and half_src.exists()

    r = executor.Runner(database.get_connection)
    r.undo(rid)
    r.wait(10)
    assert moved_src.exists() and not moved_dst.exists()


def test_interrupted_copy_is_cleaned_and_can_be_undone(db, fake_windows, root, fake_bin, monkeypatch):
    ops.clear_undo()
    monkeypatch.setattr(ops, "journal_dir", lambda: str(root / "_journal"))
    dest = fake_windows.downloads
    write(dest / "Done" / "a.txt", b"a")                       # finished item
    write(dest / "Half" / "b.txt", b"b")                       # interrupted item
    write(dest / "Half" / ("c.txt" + ops.PART), b"c")          # half-written file
    os.makedirs(root / "_journal")
    (root / "_journal" / "1-1.json").write_text(json.dumps({
        "mode": "copy", "count": 2, "paths": ["x", "y"], "destination": str(dest),
        "created": [str(dest / "Done")], "moves": [], "current": str(dest / "Half")}))
    res = ops.recover_transfers()
    assert res == {"jobs": 1, "parts_removed": 1}
    assert not (dest / "Half" / ("c.txt" + ops.PART)).exists()
    assert ops.last_undo()["label"] == "Copy of 2 items (interrupted)"
    ops.undo_last()
    assert not (dest / "Done").exists() and not (dest / "Half").exists()   # both to the Recycle Bin
    assert not os.listdir(root / "_journal")


def test_transfer_journal_is_removed_when_done(fake_windows, root, monkeypatch):
    monkeypatch.setattr(ops, "journal_dir", lambda: str(root / "_journal"))
    a = write(fake_windows.documents / "a.txt", b"a")
    ops.start_transfer([str(a)], str(fake_windows.downloads), "copy", wait=True)
    assert not os.listdir(root / "_journal")


def test_move_undo_merges_a_partly_moved_folder(fake_windows, root, monkeypatch):
    ops.clear_undo()
    monkeypatch.setattr(ops, "same_volume", lambda s, d: False)
    src = fake_windows.documents / "Trip"
    write(src / "a.jpg", b"a")
    write(src / "b.jpg", b"b")
    busy(monkeypatch, "b.jpg")
    job = ops.start_transfer([str(src)], str(fake_windows.downloads), "move", wait=True)
    assert any("kept in the original folder" in e for e in job["errors"])
    assert (src / "b.jpg").exists() and not (src / "a.jpg").exists()
    monkeypatch.setattr(fs_safe, "remove_file", REAL_REMOVE)
    res = ops.undo_last()
    assert res["errors"] == []
    assert (src / "a.jpg").exists() and (src / "b.jpg").exists()


# -- together with the lanes, the notes and Stop ---------------------------------

def test_stop_in_the_middle_of_a_copy_leaves_the_original_and_says_so(run, fake_windows, root, monkeypatch):
    monkeypatch.setattr(executor, "_same_volume", lambda s, d: False)
    src = write(fake_windows.documents / "film.mkv", b"x" * 100)
    dst = root / "E" / "film.mkv"
    real = shutil.copystat
    monkeypatch.setattr(executor.shutil, "copystat", lambda *a, **k: (real(*a, **k), run.cancel()))
    st = os.stat(src)
    run_id = run.start([{"action": "move", "src": str(src), "dst": str(dst), "size": st.st_size,
                         "mtime": st.st_mtime, "unit": False}], {})
    run.wait(10)
    conn = database.get_connection()
    ops_status = [r[0] for r in conn.execute("SELECT status FROM organiser_ops WHERE run_id=?", (run_id,))]
    conn.close()
    assert run.state["state"] == "cancelled" and ops_status == ["skipped"]
    assert src.exists() and not dst.exists() and not (root / "E" / ("film.mkv" + executor.PART)).exists()


def test_start_up_does_not_wait_for_a_drive_that_is_stuck(db, fake_windows, root, monkeypatch):
    import main
    conn = database.get_connection()
    executor.ensure_tables(conn)
    rid = conn.execute("INSERT INTO organiser_runs(created, status) VALUES (1, 'running')").lastrowid
    conn.execute("""INSERT INTO organiser_ops(run_id, seq, action, src, dst, size, unit, status)
                    VALUES (?, 0, 'move', ?, ?, 1, 0, 'running')""",
                 (rid, str(fake_windows.documents / "a.txt"), str(root / "E" / "a.txt")))
    conn.commit()
    conn.close()
    answers = threading.Event()
    monkeypatch.setattr(executor, "_settle", lambda op: (answers.wait(10), ("done", None))[1])
    monkeypatch.setattr(ops, "journal_dir", lambda: str(root / "_journal"))
    began = time.monotonic()
    main._recover_interrupted_moves()
    assert time.monotonic() - began < 2
    conn = database.get_connection()
    try:
        # Closed at once, so a new run can't be mistaken for the old one.
        assert conn.execute("SELECT status FROM organiser_runs WHERE id=?", (rid,)).fetchone()[0] == "interrupted"
        answers.set()
        for _ in range(100):
            if conn.execute("SELECT status FROM organiser_ops WHERE run_id=?", (rid,)).fetchone()[0] == "done":
                break
            time.sleep(0.05)
        assert conn.execute("SELECT status FROM organiser_ops WHERE run_id=?", (rid,)).fetchone()[0] == "done"
    finally:
        conn.close()


def test_only_journals_of_the_earlier_run_are_cleaned(db, fake_windows, root, monkeypatch):
    monkeypatch.setattr(ops, "journal_dir", lambda: str(root / "_journal"))
    os.makedirs(root / "_journal")
    (root / "_journal" / "1-1.json").write_text(json.dumps({"mode": "copy", "count": 1, "paths": [], "destination": "",
                                                            "created": [], "moves": [], "current": None}))
    left = ops.left_journals()
    (root / "_journal" / "2-1.json").write_text("{}")          # a copy that started meanwhile
    (root / "_journal" / "2-1.json.tmp").write_text("{}")
    ops.recover_transfers(left)
    assert sorted(os.listdir(root / "_journal")) == ["2-1.json", "2-1.json.tmp"]


def test_half_copies_of_read_only_files_are_removed(root):
    import unfinished
    half = root / "E" / ("repo" + executor.PART)
    os.chmod(write(half / "objects" / "ab" / "cd", b"x"), 0o444)
    assert unfinished.remove_part(str(half)) and not half.exists()
    assert unfinished.remove_part(str(half))                   # already gone: nothing to report


def test_stop_all_before_quitting(db, fake_windows, root, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(ops, "journal_dir", lambda: str(root / "_journal"))
    a = write(fake_windows.documents / "a.bin", b"a" * 10)
    monkeypatch.setattr(ops, "same_volume", lambda s, d: False)
    at_it = threading.Event()
    real = ops.TransferJob._checkpoint

    def slow(self):
        at_it.set()
        time.sleep(0.05)
        real(self)
    monkeypatch.setattr(ops.TransferJob, "_checkpoint", slow)
    monkeypatch.setattr(ops, "CHUNK", 1)
    job = ops.start_transfer([str(a)], str(fake_windows.downloads), "move")
    assert at_it.wait(5)
    client = TestClient(main.app, base_url="http://127.0.0.1:8765")
    assert client.get("/work", headers=AUTH).json()["jobs"]
    assert client.post("/work/stop-all", headers=AUTH, json={}).json() == {"stopping": True}
    for _ in range(100):
        if not client.get("/work", headers=AUTH).json()["jobs"]:
            break
        time.sleep(0.05)
    assert ops._jobs[job["id"]].state == "cancelled" and a.exists()
    assert not list(fake_windows.downloads.glob("a.bin*"))
