import time
from pathlib import Path

import pytest

import cleanup_plan as cp
from helpers import AUTH, write

NOW = 1_800_000_000.0
DAY = 86400


def iso(days_ago):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(NOW - days_ago * DAY, timezone.utc).isoformat()


def row(path, size=1000, touched=400, name=None):
    p = str(path)
    return {"path": p, "name": name or Path(p).name, "extension": Path(p).suffix.lower(),
            "size_bytes": size, "last_accessed": iso(touched), "last_modified": iso(touched), "is_symlink": 0}


@pytest.fixture
def ctx(fake_windows):
    return cp.make_ctx(NOW, str(fake_windows.home))


def plan(rows, ctx, **kw):
    return cp.build_plan(rows, ctx, **kw)


def by_id(p):
    return {r["id"]: r for r in p["rules"]}


def test_each_rule_uses_its_plain_words_thresholds(fake_windows, ctx):
    d, dl, pics = fake_windows.documents, fake_windows.downloads, fake_windows.pictures
    rows = [
        row(dl / "setup.exe", touched=15), row(dl / "new-setup.exe", touched=13),               # installers
        row(pics / "Screenshot 2026.png", touched=91), row(pics / "Screenshot new.png", touched=89),
        row(d / "wedding.mp4", size=cp.VIDEO_MIN_BYTES, touched=181),
        row(d / "small.mp4", size=cp.VIDEO_MIN_BYTES - 1, touched=400),
        row(d / "recent-big.mp4", size=500_000_000, touched=10),
        row(dl / "old-notes.txt", touched=91), row(dl / "fresh.txt", touched=89),
    ]
    r = by_id(plan(rows, ctx))
    assert r["old_installers"]["count"] == 1
    assert r["old_screenshots"]["count"] == 1
    assert r["big_old_videos"]["count"] == 1
    assert r["forgotten_downloads"]["count"] == 1


def test_every_file_is_counted_once_in_the_first_matching_rule(fake_windows, ctx):
    dl = fake_windows.downloads
    # old, big, an installer AND in Downloads: it matches three rules, belongs to the first
    rows = [row(dl / "huge-installer.iso", size=900_000_000, touched=400)]
    p = plan(rows, ctx)
    assert [(r["id"], r["count"]) for r in p["rules"]] == [("old_installers", 1)]
    assert p["total_count"] == 1 and p["total_bytes"] == 900_000_000
    # the same video found by the duplicate finder is not counted twice either
    vid = row(dl / "old-movie.mp4", size=300_000_000, touched=400)
    p = plan([vid], ctx, duplicate_extras=[vid])
    assert p["total_count"] == 1 and "duplicates" not in by_id(p)


def test_duplicates_and_junk_appear_as_page_rules(fake_windows, ctx):
    extra = row(fake_windows.documents / "copy (2).pdf", size=5000, touched=1)
    p = plan([], ctx, duplicate_extras=[extra], junk_bytes=7000, junk_count=12)
    r = by_id(p)
    assert (r["duplicates"]["count"], r["duplicates"]["bytes"], r["duplicates"]["action"]) == (1, 5000, "/duplicates")
    assert (r["junk"]["count"], r["junk"]["bytes"], r["junk"]["action"]) == (12, 7000, "/junk")
    assert p["total_bytes"] == 12000
    assert [x["id"] for x in p["rules"]] == ["junk", "duplicates"]     # biggest first


def test_protected_files_are_never_suggested(fake_windows):
    dl = fake_windows.downloads
    tax = dl / "form16-2019.pdf"
    ctx = cp.make_ctx(NOW, str(fake_windows.home), protected_paths=[str(tax)])
    rows = [row(tax, touched=900), row(dl / "old-notes.txt", touched=900)]
    p = plan(rows, ctx)
    assert by_id(p)["forgotten_downloads"]["count"] == 1 and p["protected_kept"] == 1
    assert plan(rows, ctx, duplicate_extras=[row(tax)])["protected_kept"] == 1


def test_only_the_users_own_library_folders_are_eligible(fake_windows, ctx):
    rows = [row(fake_windows.local / "Temp" / "old.exe", touched=400),
            row(fake_windows.program_files / "App" / "setup.exe", touched=400),
            row(fake_windows.windir / "Installer" / "big.iso", touched=400),
            row(fake_windows.c / "Games" / "movie.mp4", size=900_000_000, touched=400),
            row(fake_windows.downloads / ".hidden" / "x.exe", touched=400),
            row(fake_windows.downloads / "node_modules" / "y.exe", touched=400),
            row(fake_windows.downloads / "ok.exe", touched=400)]
    p = plan(rows, ctx)
    assert p["total_count"] == 1 and by_id(p)["old_installers"]["count"] == 1


def test_links_and_unknown_dates_are_left_alone(fake_windows, ctx):
    link = row(fake_windows.downloads / "link.exe", touched=400)
    link["is_symlink"] = 1
    nodate = row(fake_windows.downloads / "nodate.exe")
    nodate["last_accessed"] = nodate["last_modified"] = None
    assert plan([link, nodate], ctx)["total_count"] == 0


def test_opened_recently_counts_even_if_changed_long_ago(fake_windows, ctx):
    r = row(fake_windows.downloads / "setup.exe", touched=400)
    r["last_accessed"] = iso(2)           # opened two days ago
    assert plan([r], ctx)["total_count"] == 0


def test_items_are_biggest_first_with_ages(fake_windows, ctx):
    dl = fake_windows.downloads
    rows = [row(dl / f"s{i}.exe", size=i * 100, touched=20 + i) for i in range(1, 6)]
    items = cp.rule_items(rows, ctx, "old_installers", limit=3)
    assert [i["name"] for i in items] == ["s5.exe", "s4.exe", "s3.exe"]
    assert items[0]["age_days"] == 25 and items[0]["folder"] == str(dl)


def test_onedrive_libraries_count(fake_windows):
    od = fake_windows.home / "OneDrive"
    ctx = cp.make_ctx(NOW, str(fake_windows.home), onedrive=str(od))
    p = plan([row(od / "Downloads" / "setup.exe", touched=400)], ctx)
    assert p["total_count"] == 1


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@pytest.fixture
def client(db, fake_windows, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    import home_api
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    monkeypatch.setattr(home_api, "_junk_totals", lambda: (0, 0))
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c


def seed_scan(db, rows):
    conn = db.get_connection()
    try:
        sid = conn.execute("INSERT INTO scan_sessions(status, finished_at) VALUES ('complete', CURRENT_TIMESTAMP)").lastrowid
        for i, (path, size, cat, touched) in enumerate(rows):
            conn.execute("""INSERT INTO files(session_id, path, name, extension, size_bytes, category,
                            last_accessed, last_modified, is_symlink) VALUES (?,?,?,?,?,?,?,?,0)""",
                         (sid, str(path), Path(path).name, Path(path).suffix.lower(), size, cat,
                          iso_real(touched), iso_real(touched)))
        conn.commit()
        return sid
    finally:
        conn.close()


def iso_real(days_ago):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(time.time() - days_ago * DAY, timezone.utc).isoformat()


def test_routes_need_the_token(client):
    for path in ("/home", "/cleanup/plan", "/cleanup/rule/old_installers"):
        assert client.get(path).status_code == 401


def test_plan_and_home_from_a_scan(client, db, fake_windows):
    dl = fake_windows.downloads
    for f in (dl / "setup.exe", dl / "photo.jpg", fake_windows.documents / "notes.docx"):
        write(f, b"x")     # the plan skips files that no longer exist
    seed_scan(db, [(dl / "setup.exe", 5_000_000, "Applications", 40), (dl / "photo.jpg", 2_000, "Images", 1),
                   (fake_windows.documents / "notes.docx", 3_000, "Documents", 5)])
    plan_ = client.get("/cleanup/plan", headers=AUTH).json()
    assert plan_["has_data"] and plan_["total_bytes"] == 5_000_000 and plan_["rules"][0]["id"] == "old_installers"
    rule = client.get("/cleanup/rule/old_installers", headers=AUTH).json()
    assert [i["name"] for i in rule["items"]] == ["setup.exe"]
    assert client.get("/cleanup/rule/nope", headers=AUTH).status_code == 404
    h = client.get("/home", headers=AUTH).json()
    assert h["has_data"] and h["total_files"] == 3 and h["cleanup"]["total_count"] == 1
    assert {t["key"] for t in h["library"]} == {"Applications", "Images", "Documents"}
    assert abs(sum(t["share"] for t in h["library"]) - 1) < 1e-9
    assert h["thumbs"] == [str(dl / "photo.jpg")] and len(h["recents"]) == 3
    assert h["search"]["indexed_files"] == 0


def test_home_without_a_scan(client):
    h = client.get("/home", headers=AUTH).json()
    assert h["has_data"] is False and "drives" in h
    assert client.get("/cleanup/plan", headers=AUTH).json()["has_data"] is False


def test_files_in_protected_collections_are_left_out(client, db, fake_windows):
    import content_search.api as cs
    from content_search import embedder
    embedder.reset_cache()
    dl = fake_windows.downloads
    write(dl / "form16.txt", "Form 16 Income Tax Department. Assessment year 2025-26. TDS deducted. PAN refund")
    write(dl / "setup.exe", "MZ")
    seed_scan(db, [(dl / "form16.txt", 3000, "Documents", 900), (dl / "setup.exe", 4000, "Applications", 900)])
    cs._service = None
    svc = cs.service()
    svc.set_folders([str(dl)])
    svc.start()
    svc.wait(30)
    plan_ = client.get("/cleanup/plan", headers=AUTH).json()
    assert plan_["protected_kept"] == 1
    assert [r["id"] for r in plan_["rules"]] == ["old_installers"]
    svc.store.close_all()
    cs._service = None


def test_files_removed_since_the_scan_are_not_offered(fake_windows, ctx):
    dl = fake_windows.downloads
    gone = row(dl / "gone.exe", touched=400)
    here = write(dl / "here.exe", b"MZ")
    rows = [gone, row(here, touched=400)]
    dup_gone = row(dl / "copy.pdf", touched=1)
    p = cp.build_plan(rows, ctx, duplicate_extras=[dup_gone], exists=lambda path: Path(path).exists())
    assert p["total_count"] == 1 and by_id(p)["old_installers"]["count"] == 1
    assert cp.build_plan(rows, ctx)["total_count"] == 2      # without the check both would show


def test_plan_api_skips_deleted_files(client, db, fake_windows):
    dl = fake_windows.downloads
    write(dl / "real.exe", b"MZ")
    seed_scan(db, [(dl / "real.exe", 1000, "Applications", 40), (dl / "vanished.exe", 9000, "Applications", 40)])
    plan_ = client.get("/cleanup/plan", headers=AUTH).json()
    assert plan_["total_count"] == 1 and plan_["total_bytes"] == 1000
