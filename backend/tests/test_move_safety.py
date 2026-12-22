"""Moving folders between drives never half-deletes an original, and runs that
were cut off (crash, power cut, forced quit) are repaired on the next start."""

import json
import os
import stat

import pytest

import database
import explorer_ops as ops
import fs_safe
from helpers import write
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

    assert executor.recover(database.get_connection) == [rid]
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
