import os
import shutil
import subprocess
import time

import pytest

import papers_backup as pb
from helpers import AUTH, write
from tools import find_tool

HAS_7Z = find_tool("7z") is not None


def test_password_rules():
    assert pb.password_problem("short") and "8" in pb.password_problem("short")
    assert "numbers" in pb.password_problem("12345678")
    assert pb.password_problem("aaaaaaaa")
    assert pb.password_problem("123456789012") is None
    assert pb.password_problem("monsoon-Kochi-7") is None


def test_archive_name_and_args():
    from datetime import datetime
    assert pb.archive_name(datetime(2026, 12, 9)) == "Important papers 2026-12-09.7z"
    args = pb.build_args("list.txt", "out.7z", "pw")
    assert "-mhe=on" in args and "-t7z" in args and "-spf2" in args and "-i@list.txt" in args
    assert args[-2:] == ["--", "out.7z"]          # nothing after "--" can be taken as a switch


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
    if cs._service is not None:
        cs._service.store.close_all()


def index(client, folder):
    import content_search.api as cs
    client.post("/search/folders", headers=AUTH, json={"folders": [str(folder)]})
    client.post("/search/index/start", headers=AUTH)
    cs._service.wait(30)


def papers(fake_windows):
    d = fake_windows.documents
    write(d / "Tax" / "form16.txt", "Form 16 Income Tax Department. Assessment year 2025-26. TDS deducted. ITR refund")
    write(d / "policy.txt", "Health insurance policy number 77. Sum insured 5 lakh. Premium due. Nominee")
    write(d / "recipe.txt", "Fish curry with coconut oil")


def test_routes_need_the_token(client):
    assert client.get("/backup/papers").status_code == 401
    assert client.post("/backup/papers", json={}).status_code == 401
    assert client.get("/backup/job/x").status_code == 401


def test_info_lists_collections(client, fake_windows):
    papers(fake_windows)
    index(client, fake_windows.documents)
    r = client.get("/backup/papers", headers=AUTH).json()
    cols = {c["name"]: c for c in r["collections"]}
    assert cols["Tax"]["count"] == 1 and cols["Tax"]["default"] and cols["Insurance"]["count"] == 1
    assert r["last"] == {} and r["archive_name"].startswith("Important papers ")


def test_refuses_bad_requests(client, fake_windows, root):
    papers(fake_windows)
    index(client, fake_windows.documents)
    dest = root / "USB"
    dest.mkdir()
    body = {"collections": ["Tax"], "dest_folder": str(dest), "password": "monsoon-Kochi-7"}
    assert client.post("/backup/papers", headers=AUTH, json={**body, "password": "123"}).status_code == 400
    assert client.post("/backup/papers", headers=AUTH, json={**body, "dest_folder": str(root / "nope")}).status_code == 400
    assert client.post("/backup/papers", headers=AUTH, json={**body, "dest_folder": str(fake_windows.windir)}).status_code == 400
    assert client.post("/backup/papers", headers=AUTH, json={**body, "collections": ["Vehicle"]}).status_code == 400


@pytest.mark.skipif(not HAS_7Z, reason="7-Zip is not installed; Windows CI bundles it")
def test_encrypted_backup_end_to_end(client, fake_windows, root):
    papers(fake_windows)
    index(client, fake_windows.documents)
    dest = root / "USB"
    dest.mkdir()
    pw = "monsoon-Kochi-7"
    r = client.post("/backup/papers", headers=AUTH, json={"collections": ["Tax", "Insurance"],
                                                          "dest_folder": str(dest), "password": pw}).json()
    assert r["files"] == 2
    job = r["job"]
    for _ in range(200):
        job = client.get(f"/backup/job/{job['id']}", headers=AUTH).json()
        if job["status"] != "running":
            break
        time.sleep(0.05)
    assert job["status"] == "done", job
    archive = r["archive"]
    assert os.path.isfile(archive) and os.path.basename(archive).startswith("Important papers")
    seven = find_tool("7z")
    # names are encrypted: listing without the password fails
    no_pw = subprocess.run([seven, "l", "-p", archive], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert no_pw.returncode != 0 or "form16" not in no_pw.stdout
    listing = subprocess.run([seven, "l", f"-p{pw}", archive], capture_output=True, text=True).stdout
    assert "form16.txt" in listing and "policy.txt" in listing and "recipe.txt" not in listing
    out = root / "restore"
    subprocess.run([seven, "x", f"-p{pw}", f"-o{out}", archive], capture_output=True, check=True)
    restored = [p for p in out.rglob("form16.txt")]
    assert restored and restored[0].read_text().startswith("Form 16")
    # original files untouched; the temporary list of names is gone; last backup remembered
    assert (fake_windows.documents / "Tax" / "form16.txt").exists()
    for _ in range(50):
        last = client.get("/backup/papers", headers=AUTH).json()["last"]
        if last:
            break
        time.sleep(0.05)
    assert last["files"] == 2 and last["archive"] == archive and "password" not in str(last).lower()
    import safety
    leftovers = [n for n in os.listdir(safety.app_data_dir()) if n.startswith("wss-backup-")]
    assert leftovers == []
