import os
import shutil

import smart_optimizer as so
from helpers import write


def test_empty_folder_scan_skips_structure_programs_need(fake_windows):
    docs = fake_windows.documents
    (docs / "old" / "nested" / "deeper").mkdir(parents=True)
    (docs / "repo" / ".git" / "refs" / "tags").mkdir(parents=True)
    write(docs / "repo" / "README.md")
    (docs / "proj" / "node_modules" / "pkg").mkdir(parents=True)
    write(docs / "proj" / "main.py")
    (fake_windows.home / "AppData" / "Roaming" / "Tool" / "empty").mkdir(parents=True)

    found = {f["path"] for f in so.scan_empty_folders([str(fake_windows.home)])}
    # Only the top-most empty folder; never .git internals, node_modules,
    # AppData, or the (empty) library folders such as Music themselves.
    assert found == {str(docs / "old")}


def test_scan_root_is_never_listed(fake_windows):
    root = fake_windows.documents / "empty_root"
    root.mkdir()
    assert so.scan_empty_folders([str(root)]) == []


def test_delete_rechecks_emptiness(fake_windows, fake_bin):
    a = fake_windows.documents / "a"
    b = fake_windows.documents / "b"
    a.mkdir()
    b.mkdir()
    write(b / "new.txt")  # appeared after the scan
    r = so.delete_empty_folders([str(a), str(b)])
    assert r["deleted"] == 1 and not a.exists() and (b / "new.txt").exists()


def test_merge_refuses_nested_and_protected(fake_windows):
    src = fake_windows.documents / "Movies"
    write(src / "a.mkv")
    assert "error" in so.merge_folders(str(src), str(src / "inner"), dry_run=True)
    assert "error" in so.merge_folders(str(fake_windows.documents), str(src), dry_run=True)
    assert "error" in so.merge_folders(str(src), str(fake_windows.windir), dry_run=True)


def test_merge_moves_files_and_never_destroys_leftovers(fake_windows):
    src = fake_windows.documents / "Films"
    dst = fake_windows.documents / "Movies"
    write(src / "a.mkv", "A")
    write(src / "series" / "e1.mkv", "E1")
    write(dst / "a.mkv", "existing")

    preview = so.merge_folders(str(src), str(dst), dry_run=True)
    assert preview["moved"] == 2 and (src / "a.mkv").exists()

    result = so.merge_folders(str(src), str(dst), dry_run=False)
    assert result["moved"] == 2 and not result["errors"]
    assert (dst / "a.mkv").read_text() == "existing"
    assert (dst / "a (1).mkv").read_text() == "A"
    assert (dst / "series" / "e1.mkv").read_text() == "E1"
    assert not src.exists()  # it ended up empty, so it was removed


def test_merge_keeps_source_when_something_is_left(fake_windows, monkeypatch):
    src = fake_windows.documents / "Films"
    dst = fake_windows.documents / "Movies"
    write(src / "a.mkv")
    stuck = write(src / "locked.mkv")
    real_move = shutil.move

    def flaky_move(a, b):
        if os.path.basename(a) == "locked.mkv":
            raise OSError("in use")
        return real_move(a, b)

    monkeypatch.setattr(shutil, "move", flaky_move)
    result = so.merge_folders(str(src), str(dst), dry_run=False)
    assert result["errors"] and stuck.exists() and result["left_behind"] == 1
