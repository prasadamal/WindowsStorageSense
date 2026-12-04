import os
import sys
import time
import urllib.error
import urllib.request

import pytest
from fastapi.testclient import TestClient

import main
import quick_transfer as qt
import report_exporter
from helpers import AUTH, write


@pytest.fixture
def client(db, fake_windows):
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c


def test_requests_without_token_are_rejected(client):
    assert client.get("/drives").status_code == 401
    assert client.get("/drives", headers={"X-WSS-Token": "wrong"}).status_code == 401
    assert client.post("/downloads/delete-stale?stale_days=1").status_code == 401
    assert client.get("/drives", headers=AUTH).status_code == 200


def test_health_reports_whether_token_matches(client):
    assert client.get("/health").json()["authenticated"] is False
    assert client.get("/health", headers=AUTH).json()["authenticated"] is True


def test_foreign_host_header_rejected(client):
    # DNS rebinding: a web page served from evil.example resolved to 127.0.0.1
    r = client.get("/health", headers={**AUTH, "Host": "evil.example:8765"})
    assert r.status_code == 400


def test_cors_preflight(client):
    hdrs = {"Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-wss-token"}
    evil = client.options("/files/delete", headers={**hdrs, "Origin": "https://evil.example"})
    assert evil.headers.get("access-control-allow-origin") is None
    app = client.options("/files/delete", headers={**hdrs, "Origin": "file://"})
    assert app.status_code == 200 and app.headers["access-control-allow-origin"] == "file://"


def test_api_docs_are_not_exposed(client):
    assert client.get("/docs", headers=AUTH).status_code == 404
    assert client.get("/openapi.json", headers=AUTH).status_code == 404


def test_files_delete_protects_system_and_supports_dry_run(client, fake_windows, fake_bin):
    f = write(fake_windows.documents / "big.iso", b"x" * 100)
    body = {"paths": [str(f), str(fake_windows.windir / "System32"), str(fake_windows.home)],
            "dry_run": True}
    r = client.post("/files/delete", json=body, headers=AUTH).json()
    assert r["dry_run"] and r["deleted"] == 1 and r["bytes"] == 100 and len(r["skipped"]) == 2
    assert f.exists()
    body["dry_run"] = False
    r = client.post("/files/delete", json=body, headers=AUTH).json()
    assert r["deleted"] == 1 and not f.exists()
    assert (fake_windows.windir / "System32").exists() and fake_windows.home.exists()


def test_uninstall_never_runs_a_client_supplied_command(client, root):
    canary = root / "pwned.txt"
    cmd = f'"{sys.executable}" -c "open(r\'{canary}\', \'w\').close()"'
    r = client.post("/apps/uninstall", headers=AUTH,
                    json={"app_name": "No Such App 9f8e7d", "uninstall_cmd": cmd})
    assert r.status_code == 200 and r.json()["success"] is False
    time.sleep(0.2)
    assert not canary.exists()


def test_one_click_dry_run_changes_nothing(client, fake_windows, fake_bin, monkeypatch):
    import junk_cleaner
    monkeypatch.setattr(junk_cleaner, "is_elevated", lambda: False)
    old = write(fake_windows.local / "CrashDumps" / "x.dmp", b"d" * 10)
    (fake_windows.documents / "empty").mkdir()
    r = client.post("/cleanup/one-click", json={"dry_run": True}, headers=AUTH).json()
    steps = {s["step"]: s for s in r["steps"]}
    assert steps["Junk Cleaner"]["bytes"] == 10 and steps["Empty Folders"]["deleted"] == 1
    assert old.exists() and (fake_windows.documents / "empty").exists()
    r = client.post("/cleanup/one-click", json={}, headers=AUTH).json()
    assert not old.exists() and not (fake_windows.documents / "empty").exists()


def test_report_escapes_file_names(db):
    conn = db.get_connection()
    conn.execute("INSERT INTO scan_sessions(id, status) VALUES(1, 'complete')")
    evil = "<img src=x onerror=alert(1)>.txt"
    conn.execute(
        "INSERT INTO files(session_id, path, name, size_bytes, category) VALUES(1, ?, ?, 5, 'Other')",
        (r"C:\Users\a\\" + evil, evil),
    )
    conn.commit()
    conn.close()
    html = report_exporter.generate_html_report(1)
    assert "<img src=x" not in html and "&lt;img src=x onerror=alert(1)&gt;" in html


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def test_quick_transfer_requires_token(fake_windows):
    f = write(fake_windows.documents / "<b>notes</b>.txt" if os.name != "nt"
              else fake_windows.documents / "notes &amp.txt", b"hello")
    info = qt.start_share([str(f)], port=0)
    try:
        base = f"http://127.0.0.1:{info['port']}"
        assert _get(base + "/")[0] == 404
        assert _get(base + "/wrongtoken")[0] == 404
        assert _get(base + "/wrongtoken/0")[0] == 404
        status, body = _get(f"{base}/{info['token']}")
        assert status == 200 and f.name.encode() not in body  # escaped
        assert _get(f"{base}/{info['token']}/0") == (200, b"hello")
        assert _get(f"{base}/{info['token']}/1")[0] == 404
        assert len(info["token"]) >= 16
    finally:
        qt.stop_share()
