import time

import pytest

import duplicate_finder as dfm
import scanner
from helpers import write


def _scan(path) -> int:
    sid = scanner.start_scan([str(path)])
    for _ in range(200):
        if scanner.get_scan_status(sid)["status"] != "running":
            break
        time.sleep(0.05)
    assert scanner.get_scan_status(sid)["status"] == "complete"
    return sid


@pytest.fixture
def dupes(fake_windows, db):
    d = fake_windows.documents
    files = [write(d / "a.txt", "same content"), write(d / "sub" / "b.txt", "same content"),
             write(d / "c.txt", "same content"), write(d / "other.txt", "different!!!")]
    sid = _scan(d)
    groups = dfm.find_duplicates(sid)
    assert len(groups) == 1
    return sid, groups[0], files


def test_rescan_replaces_previous_groups(dupes):
    sid, _, _ = dupes
    dfm.find_duplicates(sid)
    dfm.find_duplicates(sid)
    assert len(dfm.get_duplicate_groups(sid)) == 1


def test_refuses_to_delete_every_copy(dupes, fake_bin):
    _, group, files = dupes
    all_paths = [f["path"] for f in group["files"]]
    result = dfm.delete_duplicates(group["group_id"], all_paths)
    assert result["deleted"] == 0 and fake_bin.received == []
    assert all(f.exists() for f in files)


def test_deletes_copies_and_keeps_one(dupes, fake_bin):
    sid, group, files = dupes
    originals = [f["path"] for f in group["files"] if f["is_original"]]
    copies = [f["path"] for f in group["files"] if not f["is_original"]]
    result = dfm.delete_duplicates(group["group_id"], copies)
    assert result["deleted"] == 2 and result["kept"] == originals[0]
    assert sorted(fake_bin.received) == sorted(copies)
    assert dfm.get_duplicate_groups(sid) == []  # one file left: no longer a group


def test_skips_file_changed_since_scan(dupes, fake_bin):
    _, group, _ = dupes
    copies = [f["path"] for f in group["files"] if not f["is_original"]]
    with open(copies[0], "w") as fh:
        fh.write("edited after scan")
    result = dfm.delete_duplicates(group["group_id"], copies)
    assert result["deleted"] == 1
    assert any("changed" in s for s in result["skipped"])


def test_keeper_must_still_match(dupes, fake_bin):
    _, group, _ = dupes
    paths = [f["path"] for f in group["files"]]
    for p in paths[:2]:  # the two we would keep no longer match
        with open(p, "w") as fh:
            fh.write("now different")
    result = dfm.delete_duplicates(group["group_id"], paths[2:])
    assert result["deleted"] == 0 and fake_bin.received == []


def test_ignores_paths_outside_the_group(dupes, fake_bin, fake_windows):
    _, group, files = dupes
    result = dfm.delete_duplicates(group["group_id"], [str(files[3])])
    assert result["deleted"] == 0 and files[3].exists()


def test_dry_run(dupes, fake_bin):
    _, group, files = dupes
    copies = [f["path"] for f in group["files"] if not f["is_original"]]
    result = dfm.delete_duplicates(group["group_id"], copies, dry_run=True)
    assert result["deleted"] == 2 and fake_bin.received == []
    assert all(f.exists() for f in files)
