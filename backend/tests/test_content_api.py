import time

import pytest
from fastapi.testclient import TestClient

import content_search.api as cs_api
import main
from content_fixtures import make_pdf
from content_search import embedder
from helpers import AUTH, write


@pytest.fixture
def client(db, fake_windows, monkeypatch):
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    embedder.reset_cache()
    monkeypatch.setattr(cs_api, "_service", None)
    from content_search import rules
    monkeypatch.setattr(rules, "_shell_folders", lambda: {})  # not the CI machine's registry
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c
    if cs_api._service is not None:
        cs_api._service.cancel()
        cs_api._service.wait(10)
        cs_api._service.store.close_all()
    embedder.reset_cache()


def wait_done(client):
    for _ in range(300):
        st = client.get("/search/index/status", headers=AUTH).json()
        if not st["running"]:
            return st
        time.sleep(0.05)
    raise AssertionError("indexing did not finish")


ROUTES = [("get", "/search/folders", None), ("post", "/search/folders", {"add": []}),
          ("get", "/search/settings", None), ("post", "/search/settings", {"ocr_enabled": True}),
          ("post", "/search/index/start", None), ("post", "/search/index/pause", None),
          ("post", "/search/index/resume", None), ("post", "/search/index/cancel", None),
          ("get", "/search/index/status", None), ("delete", "/search/index", None),
          ("post", "/search/query", {"query": "rent"})]


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_every_search_route_needs_the_token(client, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    assert getattr(client, method)(path, **kwargs).status_code == 401
    assert getattr(client, method)(path, headers={"X-WSS-Token": "wrong"}, **kwargs).status_code == 401


def test_folders_default_add_remove_and_refuse(client, fake_windows):
    r = client.get("/search/folders", headers=AUTH).json()
    assert [p.split("/")[-1].split("\\")[-1] for p in r["folders"]] == ["Documents", "Desktop", "Downloads", "Pictures"]
    r = client.post("/search/folders", headers=AUTH, json={
        "folders": [str(fake_windows.documents)],
        "add": [str(fake_windows.windir), str(fake_windows.downloads)]}).json()
    assert r["folders"] == [str(fake_windows.documents), str(fake_windows.downloads)]
    assert r["refused"][0]["reason"] == "system or program folder"
    r = client.post("/search/folders", headers=AUTH, json={"remove": [str(fake_windows.downloads)],
                                                           "exclude": [str(fake_windows.documents / "Private")]}).json()
    assert r["folders"] == [str(fake_windows.documents)]
    assert r["excluded"] == [str(fake_windows.documents / "Private")]


def test_index_and_query_end_to_end(client, fake_windows):
    write(fake_windows.documents / "lease.txt", "Monthly rent agreement with the landlord")
    make_pdf(fake_windows.documents / "pan.pdf", ["cover", "PAN number ABCDE1234F"])
    client.post("/search/folders", headers=AUTH, json={"folders": [str(fake_windows.documents)]})
    assert client.post("/search/index/start", headers=AUTH).json()["started"]
    st = wait_done(client)
    assert st["state"] == "done" and st["stats"]["files"] == 2 and st["stats"]["vectors"] >= 2
    assert st["ocr"]["available"] in (True, False) and "meaning" in st

    r = client.post("/search/query", headers=AUTH, json={"query": "pdf with my PAN number"}).json()
    top = r["results"][0]
    assert top["name"] == "pan.pdf" and top["page"] == 2 and top["kind"] == "pdf"
    assert {"path", "folder", "size", "modified", "snippet", "score", "matched_by", "why"} <= set(top)
    assert r["query"]["chips"][0]["key"] == "kind:pdf"

    assert client.post("/search/query", headers=AUTH, json={"query": "  "}).status_code == 400
    assert client.post("/search/query", headers=AUTH, json={"query": "x", "mode": "evil"}).status_code == 422


def test_settings_roundtrip_and_bounds(client):
    s = client.post("/search/settings", headers=AUTH, json={"max_file_mb": 999999, "ocr_enabled": True}).json()
    assert s["max_file_mb"] == 2048 and s["ocr_enabled"] is True
    s = client.get("/search/settings", headers=AUTH).json()
    assert s["fts5"] is True and s["enabled"] is False and s["index_path"].endswith("content_index.db")


def test_delete_index(client, fake_windows):
    write(fake_windows.documents / "a.txt", "hello there")
    client.post("/search/folders", headers=AUTH, json={"folders": [str(fake_windows.documents)]})
    client.post("/search/index/start", headers=AUTH)
    wait_done(client)
    assert client.delete("/search/index", headers=AUTH).json() == {"deleted": True}
    assert client.get("/search/index/status", headers=AUTH).json()["stats"]["files"] == 0


def test_explorer_search_uses_index_when_it_covers_the_folder(client, fake_windows):
    write(fake_windows.documents / "Invoice-March.txt", "x")
    r = client.get("/explorer/search", headers=AUTH,
                   params={"root_path": str(fake_windows.documents), "query": "invoice"}).json()
    assert r["source"] == "disk" and r["results"][0]["name"] == "Invoice-March.txt"
    client.post("/search/folders", headers=AUTH, json={"folders": [str(fake_windows.documents)]})
    client.post("/search/index/start", headers=AUTH)
    wait_done(client)
    r = client.get("/explorer/search", headers=AUTH,
                   params={"root_path": str(fake_windows.documents), "query": "invoice"}).json()
    assert r["source"] == "index" and [x["name"] for x in r["results"]] == ["Invoice-March.txt"]
    assert {"name", "path", "is_dir", "size_bytes", "modified", "extension", "icon"} <= set(r["results"][0])
