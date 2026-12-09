import os
import time
from pathlib import Path

import pytest

import database
from helpers import AUTH, age, write
from organiser import classify, executor, planner, settings as cfg, walk

DAY = 86400
NOW = time.time()


# ---------------------------------------------------------------------------
# settings and classification
# ---------------------------------------------------------------------------

def test_settings_defaults_styles_and_rule_cleanup():
    s = cfg.resolve(None)
    assert s["switches"]["keep_folders_together"] and s["layouts"]["photos"] == "year_month"
    assert cfg.resolve(None, "by_year")["layouts"]["documents"] == "year"
    assert cfg.resolve(None, "minimal")["switches"]["move_off_system"] is False
    s = cfg.resolve({"layouts": {"photos": "nonsense"}, "destination_folder": "  \\\\  ",
                     "switches": {"skip_recent_days": 9999},
                     "rules": [{"name": "x", "when": {"extensions": ["PDF", ".Docx"], "kinds": ["photos", "bogus"]},
                                "then": {"action": "explode", "to_role": "spaceship"}}]})
    assert s["layouts"]["photos"] == "year_month" and s["destination_folder"] == "My Files"
    assert s["switches"]["skip_recent_days"] == 365
    r = s["rules"][0]
    assert r["when"]["extensions"] == [".pdf", ".docx"] and r["when"]["kinds"] == ["photos"]
    assert r["then"]["action"] == "keep" and r["then"]["to_role"] is None


@pytest.mark.parametrize("name,folder,kind", [
    ("IMG_2031.jpg", "", "photos"), ("Screenshot 2026-01-01.png", "", "screenshots"),
    ("x.png", "C:\\Users\\a\\Pictures\\Screenshots", "screenshots"), ("trip.mp4", "", "videos"),
    ("song.mp3", "", "music"), ("tax.pdf", "", "documents"), ("a.xlsx", "", "documents"),
    ("b.zip", "", "archives"), ("setup.exe", "", "installers"), ("book.epub", "", "ebooks"), ("x.qwe", "", "other"),
])
def test_kinds(name, folder, kind):
    assert classify.kind_of(name, folder) == kind


def test_never_touch():
    for n in ("desktop.ini", "Thumbs.db", "Outlook.pst", "shortcut.lnk", "~$report.docx", "movie.mp4.crdownload", "a.part"):
        assert classify.never_touch(n), n
    assert not classify.never_touch("report.docx")


def test_photo_date_from_exif(tmp_path):
    from PIL import Image
    p = tmp_path / "p.jpg"
    im = Image.new("RGB", (4, 4))
    exif = Image.Exif()
    exif[306] = "2019:07:14 10:00:00"
    im.save(p, exif=exif)
    assert time.localtime(classify.photo_taken(str(p))).tm_year == 2019
    assert classify.photo_taken(str(tmp_path / "missing.jpg")) is None


# ---------------------------------------------------------------------------
# walking
# ---------------------------------------------------------------------------

def src(fake_windows, name):
    return {"name": name, "path": str(getattr(fake_windows, name.lower())), "on": True}


def test_walk_finds_files_and_keeps_folders_together(fake_windows):
    d = fake_windows.documents
    write(d / "loose.pdf", "x")
    write(d / "College" / "notes.docx", "x")
    write(d / "College" / "sem1" / "marks.pdf", "y")
    write(d / "My Games" / "save.sav", "x")                    # app-owned
    write(d / "project" / ".git" / "HEAD", "x")                # software project
    write(d / "tool" / "tool.exe", "x"); write(d / "tool" / "lib.dll", "x")   # program
    write(d / "desktop.ini", "x"); write(d / "mail.pst", "x"); write(d / ".env", "SECRET=1")
    items, left = walk.collect([src(fake_windows, "Documents")])
    by = {Path(i["path"]).name: i for i in items}
    assert set(by) == {"loose.pdf", "College"}
    assert by["College"]["unit"] and by["College"]["file_count"] == 2 and by["College"]["kind"] == "documents"
    reasons = {Path(x["path"]).name: x["reason"] for x in left}
    assert "app" in reasons["My Games"] and "project" in reasons["project"] and "program" in reasons["tool"]


def test_walk_can_open_folders_up(fake_windows):
    d = fake_windows.documents
    write(d / "College" / "sem1" / "marks.pdf", "y")
    items, _ = walk.collect([src(fake_windows, "Documents")], keep_folders_together=False)
    assert [(i["name"], i["rel"]) for i in items] == [("marks.pdf", os.path.join("College", "sem1"))]


def test_walk_skips_links(fake_windows, root):
    d = fake_windows.documents
    target = write(root / "elsewhere" / "x.txt", "x").parent
    try:
        os.symlink(target, d / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need privileges here")
    items, left = walk.collect([src(fake_windows, "Documents")])
    assert items == [] and left[0]["reason"] == "link or junction"


def test_source_folders_follow_redirection(fake_windows):
    moved = fake_windows.c / "D-drive" / "Docs"
    moved.mkdir(parents=True)
    found = walk.source_folders(str(fake_windows.home), None, {"Documents": str(moved)})
    by = {s["name"]: s for s in found}
    assert by["Documents"]["path"] == str(moved) and by["Desktop"]["default_on"] is False


# ---------------------------------------------------------------------------
# planning (pure)
# ---------------------------------------------------------------------------

@pytest.fixture
def drives(root, fake_windows):
    for n in ("D", "E", "F"):
        (root / n).mkdir(exist_ok=True)
    big = 500 * 1024 ** 3
    return [{"root": str(fake_windows.c), "role": "system", "free": big, "total": big, "label": "C:"},
            {"root": str(root / "D"), "role": "games", "free": big, "total": big, "label": "D:"},
            {"root": str(root / "E"), "role": "files", "free": big, "total": big, "label": "E:"}]


def item(path, kind=None, size=1000, days_old=100, date=None, unit=False, source="Documents", source_root=None):
    p = str(path)
    mtime = NOW - days_old * DAY
    return {"path": p, "name": Path(p).name, "size": size, "mtime": mtime, "date": date or mtime,
            "kind": kind or classify.kind_of(Path(p).name), "source": source, "source_root": source_root, "unit": unit,
            "file_count": 3 if unit else 1}


def plan(items_, drives_, home, settings=None, **kw):
    return planner.build_plan(items_, drives_, cfg.resolve(settings), str(home), NOW, exists=lambda p: False, **kw)


def ops_by_name(p):
    return {o["name"]: o for o in p["ops"]}


def ts(y, m, d=15):
    from datetime import datetime
    return datetime(y, m, d, 12).timestamp()


def test_moves_files_off_the_system_drive_into_layouts(fake_windows, drives, root):
    d = fake_windows.documents
    p = plan([item(fake_windows.pictures / "IMG_1.jpg", date=ts(2024, 3)),
              item(d / "Form16.pdf"), item(d / "College", kind="documents", unit=True),
              item(fake_windows.downloads / "trip.mp4", date=ts(2023, 1), source="Downloads")],
             drives, fake_windows.home)
    o = ops_by_name(p)
    E = root / "E" / "My Files"
    assert o["IMG_1.jpg"]["dst"] == str(E / "Photos" / "2024" / "03 March" / "IMG_1.jpg")
    assert o["Form16.pdf"]["dst"] == str(E / "Documents" / "PDFs" / "Form16.pdf")    # no collection known: by type
    assert o["College"]["dst"] == str(E / "Documents" / "College")
    assert o["trip.mp4"]["dst"] == str(E / "Videos" / "2023" / "trip.mp4")
    assert all(x["cross_drive"] for x in o.values())
    s = p["summary"]
    assert s["by_action"]["move"]["count"] == 4 and s["by_action"]["move"]["files"] == 6
    e = next(x for x in s["drives"] if x["root"] == str(root / "E"))
    assert e["incoming"] == 4000 and e["free_after"] == e["free"] - 4000


def test_collections_name_document_folders(fake_windows, drives, root):
    f = fake_windows.documents / "Form16.pdf"
    p = plan([item(f)], drives, fake_windows.home, collections={str(f): ["Tax", "IDs & Certificates"]})
    assert p["ops"][0]["dst"] == str(root / "E" / "My Files" / "Documents" / "Tax" / "Form16.pdf")


def test_media_drive_gets_photos_videos_music(fake_windows, drives, root):
    drives = drives + [{"root": str(root / "F"), "role": "media", "free": 10 ** 12, "total": 10 ** 12}]
    p = plan([item(fake_windows.pictures / "a.jpg", date=ts(2022, 12)), item(fake_windows.documents / "b.pdf")],
             drives, fake_windows.home)
    o = ops_by_name(p)
    assert o["a.jpg"]["dst"].startswith(str(root / "F" / "My Files" / "Photos" / "2022" / "12 December"))
    assert o["b.pdf"]["dst"].startswith(str(root / "E"))


def test_tidy_in_place_without_another_drive(fake_windows, drives):
    only_c = [drives[0]]
    p = plan([item(fake_windows.downloads / "a.jpg", date=ts(2021, 5), source="Downloads"),
              item(fake_windows.downloads / "b.docx", source="Downloads"),
              item(fake_windows.documents / "College", kind="documents", unit=True)], only_c, fake_windows.home)
    o = ops_by_name(p)
    assert o["a.jpg"]["dst"] == str(fake_windows.pictures / "2021" / "05 May" / "a.jpg")
    assert o["b.docx"]["dst"] == str(fake_windows.documents / "Word" / "b.docx")
    assert o["College"]["action"] == "keep" and not o["a.jpg"]["cross_drive"]
    # the same with a files drive but "don't move drives"
    p2 = plan([item(fake_windows.downloads / "b.docx", source="Downloads")], drives, fake_windows.home,
              {"switches": {"move_off_system": False}})
    assert p2["ops"][0]["dst"] == str(fake_windows.documents / "Word" / "b.docx")


def test_recent_unknown_and_already_placed_files_stay(fake_windows, drives, root):
    already = root / "E" / "My Files" / "Documents" / "PDFs" / "x.pdf"
    p = plan([item(fake_windows.documents / "new.pdf", days_old=2), item(fake_windows.documents / "data.qwe"),
              item(already, source="Documents")], drives + [], fake_windows.home)
    o = ops_by_name(p)
    assert o["new.pdf"]["action"] == "keep" and "changed in the last 7 days" in o["new.pdf"]["reason"]
    assert o["data.qwe"]["reason"] == "unknown file type"
    assert o["x.pdf"]["reason"] == "already in the right place"
    assert p["summary"]["kept_reasons"]["unknown file type"] == 1


def test_custom_rules_first_match_wins(fake_windows, drives, root):
    d = fake_windows.documents
    rules = [{"name": "keep pdfs", "when": {"extensions": [".pdf"]}, "then": {"action": "keep"}},
             {"name": "bin images", "when": {"kinds": ["photos", "screenshots"]}, "then": {"action": "recycle"}},
             {"name": "tax by year", "when": {"collections": ["Tax"]}, "then": {"action": "move", "folder": "Tax/{year}"}},
             {"name": "big videos", "when": {"kinds": ["videos"], "larger_than_mb": 1}, "then": {"action": "move", "to_role": "system"}}]
    tax = d / "itr.docx"
    p = plan([item(d / "a.pdf"), item(d / "b.jpg"), item(tax, date=ts(2025, 6)), item(d / "big.mp4", size=5 * 1024 ** 2)],
             drives, fake_windows.home, {"rules": rules}, collections={str(tax): ["Tax"]})
    o = ops_by_name(p)
    assert (o["a.pdf"]["action"], o["a.pdf"]["reason"]) == ("keep", "rule: keep pdfs")
    assert o["b.jpg"]["action"] == "recycle"
    assert o["itr.docx"]["dst"] == str(root / "E" / "My Files" / "Tax" / "2025" / "itr.docx")
    # "system" means: stay on C, tidied into the user's own Videos folder (never C:\My Files)
    assert o["big.mp4"]["dst"] == str(fake_windows.home / "Videos" / str(time.localtime(o["big.mp4"]["mtime"]).tm_year) / "big.mp4")


def test_rule_conditions(fake_windows, drives):
    rule = lambda when: {"rules": [{"name": "r", "when": when, "then": {"action": "keep"}}]}  # noqa: E731
    f = item(fake_windows.downloads / "Bank Statement.pdf", size=3 * 1024 ** 2, days_old=400, source="Downloads")
    for when, hit in [({"name_contains": "statement"}, True), ({"name_contains": "invoice"}, False),
                      ({"sources": ["Downloads"]}, True), ({"sources": ["Desktop"]}, False),
                      ({"older_than_days": 365}, True), ({"older_than_days": 500}, False),
                      ({"newer_than_days": 30}, False), ({"larger_than_mb": 2}, True), ({"smaller_than_mb": 2}, False)]:
        r = ops_by_name(plan([f], drives, fake_windows.home, rule(when)))["Bank Statement.pdf"]
        assert (r["reason"] == "rule: r") is hit, when


def test_name_clashes_get_numbers(fake_windows, drives, root):
    a, b = fake_windows.documents / "x.pdf", fake_windows.downloads / "x.pdf"
    existing = str(root / "E" / "My Files" / "Documents" / "PDFs" / "x.pdf")
    p = planner.build_plan([item(a), item(b, source="Downloads")], drives, cfg.resolve(None), str(fake_windows.home),
                           NOW, exists=lambda path: path == existing)
    dsts = sorted(o["dst"] for o in p["ops"])
    assert dsts == [existing.replace("x.pdf", "x (2).pdf"), existing.replace("x.pdf", "x (3).pdf")]


def test_not_enough_space_keeps_files(fake_windows, drives):
    drives[2].update(free=planner.RESERVE_MIN + 1500, total=10 ** 6)
    p = plan([item(fake_windows.documents / "a.pdf", size=1000), item(fake_windows.documents / "b.pdf", size=1000)],
             drives, fake_windows.home)
    o = ops_by_name(p)
    assert o["a.pdf"]["action"] == "move" and "not enough free space" in o["b.pdf"]["reason"]


def test_protected_places_are_never_sources_or_targets(fake_windows, drives, root):
    drives[2]["root"] = str(fake_windows.windir)     # a "files drive" inside Windows: refused
    p = plan([item(fake_windows.documents / "a.pdf"), item(fake_windows.program_files / "x.pdf")],
             drives, fake_windows.home)
    assert all(o["action"] == "keep" for o in p["ops"])


def test_installer_switch(fake_windows, drives):
    p = plan([item(fake_windows.downloads / "setup.exe", days_old=40, source="Downloads"),
              item(fake_windows.downloads / "new.exe", days_old=10, source="Downloads")],
             drives, fake_windows.home, {"switches": {"recycle_old_installers": True}})
    o = ops_by_name(p)
    assert o["setup.exe"]["action"] == "recycle" and o["new.exe"]["action"] == "move"


def test_suggested_roles(root):
    big, small = 2 * 10 ** 12, 10 ** 12
    ds = [{"root": "C:\\", "total": small}, {"root": "D:\\", "total": big}, {"root": "E:\\", "total": small},
          {"root": "G:\\", "total": small, "drive_type": "Removable"}]
    assert planner.suggest_roles(ds, "C:\\") == {"C:\\": "system", "D:\\": "games", "E:\\": "files", "G:\\": "untouched"}
    assert planner.suggest_roles(ds, "C:\\", ["E:\\SteamLibrary\\common\\x"])["E:\\"] == "games"
    assert planner.suggest_roles(ds[:2], "C:\\") == {"C:\\": "system", "D:\\": "files"}


def test_game_advice_never_moves_games(root):
    ds = [{"root": "C:\\", "role": "system"}, {"root": "D:\\", "role": "games", "label": "D:"}]
    games = [{"name": "Hades", "platform": "Steam", "install_path": "C:\\Steam\\steamapps\\common\\Hades", "size_bytes": 10, "is_stale": True},
             {"name": "Forza", "platform": "Xbox", "install_path": "D:\\XboxGames\\Forza", "size_bytes": 50, "is_stale": False}]
    a = planner.game_advice(games, ds)
    assert [g["name"] for g in a["to_move"]] == ["Hades"] and "Steam" in a["to_move"][0]["how"] and "D:" in a["to_move"][0]["how"]
    assert a["not_played_bytes"] == 10


# ---------------------------------------------------------------------------
# executor
# ---------------------------------------------------------------------------

@pytest.fixture
def run(db):
    r = executor.Runner(database.get_connection)
    yield r
    r.wait(10)


def op(src, dst, unit=False, action="move", source_root=None):
    st = os.stat(src)
    return {"action": action, "src": str(src), "dst": str(dst) if dst else None, "size": st.st_size if not unit else 1,
            "mtime": st.st_mtime, "unit": unit, "source_root": str(source_root) if source_root else None}


def test_same_drive_move_and_undo(run, fake_windows, root):
    d = fake_windows.documents
    a = write(d / "sub" / "a.pdf", "hello")
    dst = root / "E" / "My Files" / "Documents" / "a.pdf"
    rid = run.start([op(a, dst, source_root=d)], {})
    run.wait(10)
    assert run.state["state"] == "done" and run.state["moved"] == 1
    assert dst.read_text() == "hello" and not a.exists() and not (d / "sub").exists()   # emptied folder removed
    run.undo(rid)
    run.wait(10)
    assert a.read_text() == "hello" and not dst.exists() and not (root / "E" / "My Files").exists()


def test_cross_drive_move_is_verified(run, fake_windows, root, monkeypatch):
    monkeypatch.setattr(executor, "_same_volume", lambda s, d: False)
    a = write(fake_windows.documents / "a.pdf", b"x" * 5000)
    dst = root / "E" / "a.pdf"
    run.start([op(a, dst)], {})
    run.wait(10)
    assert dst.read_bytes() == b"x" * 5000 and not a.exists()
    assert not Path(str(dst) + executor.PART).exists()


def test_bad_copy_keeps_the_original(run, fake_windows, root, monkeypatch):
    monkeypatch.setattr(executor, "_same_volume", lambda s, d: False)
    real = executor.file_hash
    monkeypatch.setattr(executor, "file_hash", lambda p: "different" if p.endswith(executor.PART) else real(p))
    a = write(fake_windows.documents / "a.pdf", "precious")
    dst = root / "E" / "a.pdf"
    run.start([op(a, dst)], {})
    run.wait(10)
    assert run.state["failed"] == 1 and a.read_text() == "precious"
    assert not dst.exists() and not Path(str(dst) + executor.PART).exists()


def test_never_overwrites_and_skips_changed_files(run, fake_windows, root):
    a = write(fake_windows.documents / "a.pdf", "a")
    b = write(fake_windows.documents / "b.pdf", "b")
    dst_a = write(root / "E" / "a.pdf", "someone else's")
    op_b = op(b, root / "E" / "b.pdf")
    write(b, "changed after the preview")
    run.start([op(a, dst_a), op_b], {})
    run.wait(10)
    assert dst_a.read_text() == "someone else's" and a.exists()
    assert run.state["failed"] == 1 and run.state["skipped"] == 1 and b.exists()


def test_folder_unit_move_across_drives(run, fake_windows, root, monkeypatch):
    monkeypatch.setattr(executor, "_same_volume", lambda s, d: False)
    u = fake_windows.documents / "College"
    write(u / "a.pdf", "1"); write(u / "sem" / "b.pdf", "2")
    dst = root / "E" / "My Files" / "Documents" / "College"
    rid = run.start([op(u, dst, unit=True)], {})
    run.wait(10)
    assert (dst / "sem" / "b.pdf").read_text() == "2" and not u.exists()
    run.undo(rid)
    run.wait(10)
    assert (u / "sem" / "b.pdf").read_text() == "2" and not dst.exists()


def test_recycle_goes_to_the_recycle_bin(run, fake_windows, fake_bin):
    a = write(fake_windows.downloads / "setup.exe", "MZ")
    run.start([op(a, None, action="recycle")], {})
    run.wait(10)
    assert run.state["recycled"] == 1 and fake_bin.received == [str(a)]


def test_protected_source_is_refused_even_if_planned(run, fake_windows, root):
    a = write(fake_windows.windir / "System32" / "x.dll", "x")
    run.start([op(a, root / "E" / "x.dll")], {})
    run.wait(10)
    assert run.state["failed"] == 1 and a.exists()


def test_cancel_stops_between_files(run, fake_windows, root):
    files = [write(fake_windows.documents / f"f{i}.pdf", "x") for i in range(50)]
    run.start([op(f, root / "E" / f.name) for f in files], {})
    run.cancel()
    run.wait(10)
    assert run.state["state"] in ("cancelled", "done")
    moved = sum(1 for f in files if not f.exists())
    assert moved == run.state["moved"]


# ---------------------------------------------------------------------------
# API end to end
# ---------------------------------------------------------------------------

@pytest.fixture
def client(db, fake_windows, root, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    import organiser.api as oapi
    for n in ("D", "E"):
        (root / n).mkdir(exist_ok=True)
    big = 500 * 1024 ** 3
    fake = [{"path": str(fake_windows.c), "label": "C:", "free_bytes": big, "total_bytes": big, "drive_type": "SSD"},
            {"path": str(root / "D"), "label": "D:", "free_bytes": big, "total_bytes": 2 * big, "drive_type": "HDD"},
            {"path": str(root / "E"), "label": "E:", "free_bytes": big, "total_bytes": big, "drive_type": "HDD"}]
    monkeypatch.setattr(oapi, "list_drives", lambda: fake)
    monkeypatch.setattr(oapi, "_system_root", lambda: str(fake_windows.c))
    monkeypatch.setattr(oapi, "_runner", None)
    monkeypatch.setattr("content_search.rules._shell_folders", lambda: {})
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c
    if oapi._runner:
        oapi._runner.wait(10)


def test_routes_need_the_token(client):
    for m, u in (("get", "/organiser/setup"), ("post", "/organiser/plan"), ("post", "/organiser/apply"),
                 ("get", "/organiser/status"), ("get", "/organiser/runs"), ("post", "/organiser/runs/1/undo")):
        assert getattr(client, m)(u).status_code == 401


def test_setup_plan_apply_undo(client, fake_windows, root):
    d = fake_windows.documents
    pdf = age(write(d / "report.pdf", "r"), 30)
    pic = age(write(fake_windows.pictures / "IMG_9.png", "p"), 30)
    write(d / "College" / "a.docx", "c"); age(d / "College" / "a.docx", 30)
    fresh = write(d / "today.pdf", "t")
    s = client.get("/organiser/setup", headers=AUTH).json()
    roles = {x["root"]: x["role"] for x in s["drives"]}
    assert roles == {str(fake_windows.c): "system", str(root / "D"): "games", str(root / "E"): "files"}
    assert {x["name"] for x in s["sources"] if x["on"]} >= {"Documents", "Pictures", "Downloads"}
    assert len(s["rule_presets"]) >= 10 and "tidy" in {x["id"] for x in s["styles"]}

    p = client.post("/organiser/plan", headers=AUTH, json={}).json()
    moves = {Path(o["src"]).name: o for o in p["preview"]}
    assert set(moves) == {"report.pdf", "IMG_9.png", "College"}
    assert p["summary"]["kept_reasons"].get("changed in the last 7 days") == 1
    assert client.post("/organiser/apply", headers=AUTH, json={"plan_id": p["plan_id"]}).status_code == 400
    r = client.post("/organiser/apply", headers=AUTH, json={"plan_id": p["plan_id"], "confirm": True,
                                                           "exclude": [str(pic)]}).json()
    assert r["operations"] == 2
    import organiser.api as oapi
    oapi._runner.wait(10)
    st = client.get("/organiser/status", headers=AUTH).json()
    assert st["state"] == "done" and st["moved"] == 2
    E = root / "E" / "My Files"
    assert (E / "Documents" / "PDFs" / "report.pdf").exists() and (E / "Documents" / "College" / "a.docx").exists()
    assert pic.exists() and fresh.exists() and not pdf.exists()
    assert client.post("/organiser/apply", headers=AUTH, json={"plan_id": p["plan_id"], "confirm": True}).status_code == 404

    runs = client.get("/organiser/runs", headers=AUTH).json()["runs"]
    assert runs[0]["moved"] == 2
    client.post(f"/organiser/runs/{runs[0]['id']}/undo", headers=AUTH)
    oapi._runner.wait(10)
    assert pdf.exists() and (d / "College" / "a.docx").exists() and not E.exists()
    assert client.get("/organiser/runs", headers=AUTH).json()["runs"][0]["undone"] == 1


def test_settings_roundtrip_and_style(client):
    s = client.post("/organiser/settings", headers=AUTH, json={"settings": {"destination_folder": "Sorted"},
                                                               "style": "by_year"}).json()
    assert s["destination_folder"] == "Sorted" and s["layouts"]["photos"] == "year"
    assert client.get("/organiser/setup", headers=AUTH).json()["settings"]["destination_folder"] == "Sorted"


@pytest.mark.parametrize("name,expected", [
    ("Screenshot 2025-02-01 101010.png", (2025, 2, 1)), ("IMG-20240312-WA0001.jpg", (2024, 3, 12)),
    ("IMG_20230101_120000.jpg", (2023, 1, 1)), ("PXL_20240105_093000123.jpg", (2024, 1, 5)),
    ("VID_20221231_235959.mp4", (2022, 12, 31)),
])
def test_dates_in_camera_file_names(name, expected):
    t = time.localtime(classify.name_date(name))
    assert (t.tm_year, t.tm_mon, t.tm_mday) == expected


@pytest.mark.parametrize("name", ["invoice 20231399.pdf", "IMG_1234.jpg", "order-120240312.jpg", "2099-01-01.png", "notes.txt"])
def test_no_date_in_name(name):
    assert classify.name_date(name, now=time.time()) is None


def test_walk_uses_the_date_in_a_screenshot_name(fake_windows):
    write(fake_windows.pictures / "Screenshot 2021-06-30.png", "x")
    items, _ = walk.collect([src(fake_windows, "Pictures")])
    assert time.localtime(items[0]["date"]).tm_year == 2021
