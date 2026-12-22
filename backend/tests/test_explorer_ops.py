"""File browser engine: copy/move jobs, name clashes, undo, Recycle Bin, properties."""

import os
import time

import pytest

import explorer_ops as ops
import file_explorer as fe
import recycle_bin as rb


@pytest.fixture(autouse=True)
def _clean_undo():
    ops.clear_undo()
    yield
    ops.clear_undo()


def write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def run(paths, dest, mode, conflict="keep_both"):
    return ops.start_transfer([str(p) for p in paths], str(dest), mode, conflict, wait=True)


def test_copy_file_and_folder_with_progress(fake_windows):
    docs, dl = fake_windows.documents, fake_windows.downloads
    a = write(docs / "a.txt", b"hello")
    write(docs / "Trip" / "day1.jpg", b"1" * 1000)
    write(docs / "Trip" / "inner" / "day2.jpg", b"2" * 2000)
    job = run([a, docs / "Trip"], dl, "copy")
    assert job["state"] == "done", job
    assert job["total_bytes"] == job["done_bytes"] == 3005
    assert job["total_files"] == job["done_files"] == 3
    assert (dl / "a.txt").read_bytes() == b"hello"
    assert (dl / "Trip" / "inner" / "day2.jpg").stat().st_size == 2000
    assert a.exists()
    assert not list(dl.rglob("*" + ops.PART))


def test_conflict_keep_both_skip_replace(fake_windows, fake_bin):
    docs, dl = fake_windows.documents, fake_windows.downloads
    src = write(docs / "bill.pdf", b"new")
    write(dl / "bill.pdf", b"old")

    plan = ops.plan_transfer([str(src)], str(dl), "copy")
    assert [c["name"] for c in plan["conflicts"]] == ["bill.pdf"]

    run([src], dl, "copy", "skip")
    assert (dl / "bill.pdf").read_bytes() == b"old"

    run([src], dl, "copy", "keep_both")
    assert (dl / "bill (1).pdf").read_bytes() == b"new"

    job = run([src], dl, "copy", "replace")
    assert (dl / "bill.pdf").read_bytes() == b"new"
    assert job["replaced"] == [str(dl / "bill.pdf")]
    assert fake_bin.received == [str(dl / "bill.pdf")]  # old one is in the Recycle Bin


def test_replace_on_folders_merges(fake_windows, fake_bin):
    docs, dl = fake_windows.documents, fake_windows.downloads
    write(docs / "Photos" / "a.jpg", b"A-new")
    write(docs / "Photos" / "b.jpg", b"B")
    write(dl / "Photos" / "a.jpg", b"A-old")
    write(dl / "Photos" / "c.jpg", b"C")
    run([docs / "Photos"], dl, "copy", "replace")
    assert sorted(p.name for p in (dl / "Photos").iterdir()) == ["a.jpg", "b.jpg", "c.jpg"]
    assert (dl / "Photos" / "a.jpg").read_bytes() == b"A-new"
    assert len(fake_bin.received) == 1


def test_copy_into_same_folder_makes_a_copy(fake_windows):
    a = write(fake_windows.documents / "a.txt")
    run([a], fake_windows.documents, "copy")
    assert (fake_windows.documents / "a (1).txt").exists()


def test_move_same_drive_and_undo(fake_windows):
    docs, dl = fake_windows.documents, fake_windows.downloads
    a = write(docs / "a.txt")
    run([a], dl, "move")
    assert not a.exists() and (dl / "a.txt").exists()
    assert ops.last_undo()["label"] == "Move of 1 item"
    res = ops.undo_last()
    assert res["errors"] == []
    assert a.exists() and not (dl / "a.txt").exists()


def test_move_across_drives_checks_before_deleting(fake_windows, monkeypatch):
    monkeypatch.setattr(ops, "same_volume", lambda s, d: False)
    docs, dl = fake_windows.documents, fake_windows.downloads
    write(docs / "Trip" / "x.jpg", b"x" * 100)
    write(docs / "Trip" / "sub" / "y.jpg", b"y" * 100)
    job = run([docs / "Trip"], dl, "move")
    assert job["state"] == "done" and job["errors"] == []
    assert not (docs / "Trip").exists()
    assert (dl / "Trip" / "sub" / "y.jpg").read_bytes() == b"y" * 100


def test_bad_copy_keeps_original(fake_windows, monkeypatch):
    monkeypatch.setattr(ops, "same_volume", lambda s, d: False)
    import fs_safe
    real = fs_safe.file_hash
    monkeypatch.setattr(fs_safe, "file_hash", lambda p: real(p) + ("!" if "Downloads" in p else ""))
    a = write(fake_windows.documents / "a.txt", b"keep me")
    job = run([a], fake_windows.downloads, "move")
    assert a.exists()
    assert "did not match" in job["errors"][0]


def test_move_refuses_protected_items(fake_windows):
    sys_file = write(fake_windows.windir / "System32" / "kernel.dll")
    job = run([sys_file], fake_windows.downloads, "move")
    assert sys_file.exists()
    assert job["errors"]


def test_cannot_copy_folder_into_itself(fake_windows):
    trip = fake_windows.documents / "Trip"
    write(trip / "a.txt")
    (trip / "sub").mkdir()
    plan = ops.plan_transfer([str(trip)], str(trip / "sub"), "copy")
    assert "inside itself" in plan["problems"][0]


def test_cancel_leaves_no_part_files(fake_windows, monkeypatch):
    monkeypatch.setattr(ops, "CHUNK", 1024)
    big = write(fake_windows.documents / "big.bin", b"z" * 200_000)
    job = ops.TransferJob(99, "copy", [str(big)], str(fake_windows.downloads), "keep_both")
    calls = {"n": 0}
    real = job._checkpoint

    def checkpoint():
        calls["n"] += 1
        if calls["n"] == 20:
            job._cancel.set()
        real()

    job._checkpoint = checkpoint
    job.run()
    assert job.state == "cancelled"
    assert list(fake_windows.downloads.iterdir()) == []


def test_pause_and_resume(fake_windows, monkeypatch):
    monkeypatch.setattr(ops, "CHUNK", 1024)
    big = write(fake_windows.documents / "big.bin", b"z" * 50_000)
    job = ops.start_transfer([str(big)], str(fake_windows.downloads), "copy")
    ops.control(job["id"], "pause")
    ops.control(job["id"], "resume")
    for _ in range(200):
        if ops.get_job(job["id"]).public()["state"] == "done":
            break
        time.sleep(0.01)
    assert (fake_windows.downloads / "big.bin").stat().st_size == 50_000


def test_undo_copy_rename_and_new_folder(fake_windows, fake_bin):
    docs, dl = fake_windows.documents, fake_windows.downloads
    a = write(docs / "a.txt")
    run([a], dl, "copy")
    ops.undo_last()
    assert not (dl / "a.txt").exists() and fake_bin.received == [str(dl / "a.txt")]

    new = ops.rename_with_undo(str(a), "b.txt")
    assert os.path.exists(new)
    ops.undo_last()
    assert a.exists()

    folder = docs / "New folder"
    folder.mkdir()
    ops.record_undo("new_folder", "New folder", path=str(folder))
    ops.undo_last()
    assert not folder.exists()
    assert ops.undo_last()["errors"] == ["Nothing to undo"]


def test_listing_hides_hidden_and_reports_cloud(fake_windows):
    write(fake_windows.documents / ".secret")
    write(fake_windows.documents / "plain.txt")
    listing = fe.list_directory(str(fake_windows.documents))
    assert [e["name"] for e in listing["entries"]] == ["plain.txt"]
    assert listing["hidden_count"] == 1
    assert fe.cloud_state(fe.ATTR_RECALL_ON_DATA_ACCESS) == "online"
    assert fe.cloud_state(fe.ATTR_PINNED) == "pinned"
    assert fe.cloud_state(0) is None


def test_properties_counts_folder(fake_windows):
    write(fake_windows.documents / "T" / "a.txt", b"12345")
    write(fake_windows.documents / "T" / "s" / "b.txt", b"123")
    info = ops.properties(str(fake_windows.documents / "T"))
    assert (info["files"], info["folders"], info["size_bytes"]) == (2, 1, 8)
    assert info["type"] == "Folder"
    assert ops.properties(str(fake_windows.documents / "T" / "a.txt"))["type"] == "Text file"


# -- Recycle Bin -------------------------------------------------------------

def make_bin(root, original, data=b"data", deleted_at=None, ident="ABC123"):
    folder = root / "$Recycle.Bin" / "S-1-5-21-1"
    folder.mkdir(parents=True, exist_ok=True)
    ext = os.path.splitext(original)[1]
    (folder / f"$R{ident}{ext}").write_bytes(data)
    (folder / f"$I{ident}{ext}").write_bytes(rb.build_info(original, len(data), deleted_at or time.time()))
    return [str(root / "$Recycle.Bin")]


def test_parse_v1_and_v2_records():
    v2 = rb.parse_info(rb.build_info(r"C:\Users\a\x.txt", 10, 1_700_000_000))
    assert v2["original"] == r"C:\Users\a\x.txt" and v2["size"] == 10
    assert abs(v2["deleted_at"] - 1_700_000_000) < 1
    import struct
    v1 = struct.pack("<qqq", 1, 5, 0) + r"D:\y.doc".encode("utf-16-le").ljust(520, b"\0")
    assert rb.parse_info(v1)["original"] == r"D:\y.doc"
    assert rb.parse_info(b"junk") is None


def test_list_and_restore(fake_windows, root):
    original = str(fake_windows.documents / "notes.txt")
    roots = make_bin(root, original, b"hello")
    items = rb.list_items(roots)
    assert [i["name"] for i in items] == ["notes.txt"]
    res = rb.restore([items[0]["id"]], roots)
    assert res["errors"] == []
    assert open(original, "rb").read() == b"hello"
    assert rb.list_items(roots) == []


def test_restore_never_replaces(fake_windows, root):
    original = fake_windows.documents / "notes.txt"
    write(original, b"current")
    roots = make_bin(root, str(original), b"old")
    rb.restore([rb.list_items(roots)[0]["id"]], roots)
    assert original.read_bytes() == b"current"
    assert (fake_windows.documents / "notes (1).txt").read_bytes() == b"old"


def test_restore_refuses_protected_places(fake_windows, root):
    roots = make_bin(root, str(fake_windows.windir / "System32" / "x.dll"))
    res = rb.restore([rb.list_items(roots)[0]["id"]], roots)
    assert res["restored"] == [] and res["errors"]


def test_undo_delete_restores_from_bin(fake_windows, root):
    original = str(fake_windows.documents / "gone.txt")
    roots = make_bin(root, original, b"back")
    ops.record_undo("delete", "Delete of 1 item", paths=[original])
    res = ops.undo_last(restore_from_bin=lambda p, s: rb.restore_paths(p, s, roots))
    assert res["errors"] == []
    assert open(original, "rb").read() == b"back"


# -- API ---------------------------------------------------------------------

from helpers import AUTH  # noqa: E402


@pytest.fixture
def client(db, fake_windows, monkeypatch):
    from fastapi.testclient import TestClient
    import content_search.api as cs
    import main
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    monkeypatch.setattr(cs, "_service", None)
    monkeypatch.setattr("scanner.list_drives", lambda: [])
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c


def test_api_transfer_rename_delete_and_undo(client, fake_windows, fake_bin):
    docs, dl = fake_windows.documents, fake_windows.downloads
    write(docs / "a.txt", b"1")
    r = client.post("/explorer/transfer", headers=AUTH,
                    json={"paths": [str(docs / "a.txt")], "destination": str(dl), "mode": "copy"})
    job_id = r.json()["id"]
    for _ in range(200):
        if client.get(f"/explorer/transfer/{job_id}", headers=AUTH).json()["state"] == "done":
            break
        time.sleep(0.01)
    assert (dl / "a.txt").exists()
    assert client.get("/explorer/undo", headers=AUTH).json()["label"] == "Copy of 1 item"

    r = client.post("/explorer/rename", headers=AUTH, json={"path": str(dl / "a.txt"), "new_name": "b.txt"})
    assert r.status_code == 200 and (dl / "b.txt").exists()
    client.post("/explorer/undo", headers=AUTH)
    assert (dl / "a.txt").exists()

    r = client.post("/explorer/delete", headers=AUTH, json={"paths": [str(dl / "a.txt")]})
    assert r.json()["deleted"] == [str(dl / "a.txt")]
    assert client.get("/explorer/undo", headers=AUTH).json()["label"] == "Delete of 1 item"

    assert client.get("/explorer/properties", headers=AUTH, params={"path": str(docs)}).json()["is_dir"]
    assert "items" in client.get("/explorer/recycle-bin", headers=AUTH).json()
    assert client.get("/explorer/transfers", headers=AUTH).status_code == 200
    assert client.get("/explorer/clipboard", headers=AUTH).status_code == 200


# -- Windows only ------------------------------------------------------------

windows = pytest.mark.skipif(os.name != "nt", reason="Windows shell and junctions exist only on Windows")


@windows
def test_copy_does_not_follow_junctions(fake_windows):
    import _winapi
    docs = fake_windows.documents
    write(docs / "Trip" / "a.jpg")
    write(fake_windows.windir / "System32" / "big.dll", b"s" * 10)
    _winapi.CreateJunction(str(fake_windows.windir), str(docs / "Trip" / "loop"))
    job = run([docs / "Trip"], fake_windows.downloads, "copy")
    assert (fake_windows.downloads / "Trip" / "a.jpg").exists()
    assert not (fake_windows.downloads / "Trip" / "loop").exists()
    assert any("junction" in s for s in job["skipped"])


@windows
def test_shell_verbs_listed(root):
    # Not fake_windows: PowerShell needs the real SystemRoot and friends.
    import win_shell
    f = write(root / "a.txt", b"hello")
    verbs = win_shell.list_verbs(str(f))
    assert verbs, "Windows offered no actions for a text file"
    assert all(v["label"].lower() not in win_shell.HIDDEN_VERBS for v in verbs)


@windows
def test_windows_clipboard_round_trip(root):
    import win_shell
    f = write(root / "a.txt")
    try:
        win_shell.write_clipboard([str(f)], "cut")
        got = win_shell.read_clipboard()
    except OSError as exc:  # CI runners may have no interactive clipboard
        pytest.skip(f"clipboard unavailable: {exc}")
    assert got["paths"] == [str(f)] and got["mode"] == "cut"
