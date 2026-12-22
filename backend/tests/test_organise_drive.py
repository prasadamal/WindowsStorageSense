"""Organise a whole drive: deep and custom checks, what folders are, movies and TV,
game installers, private folders, and moving Windows' own folders."""

import os
import time
from pathlib import Path

import pytest

import cleanup_plan
import private_area
from helpers import AUTH, age, write
from organiser import executor, known_folders, planner, settings as cfg, understand, walk

DAY = 86400


# -- recognising things ------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("Breaking.Bad.S02E03.720p.mkv", {"kind": "tv", "show": "Breaking Bad"}),
    ("friends 1x05.avi", {"kind": "tv", "show": "friends"}),
    ("The.Dark.Knight.2008.1080p.BluRay.x264.mkv", {"kind": "movies", "title": "The Dark Knight"}),
    ("Inception (2010).mp4", {"kind": "movies", "title": "Inception"}),
    ("VID_20240101_1200.mp4", None),
    ("Birthday party.mp4", None),
    ("2019 Goa trip.mp4", None),
])
def test_video_kinds(name, expected):
    assert understand.video_kind(name, 900 * 1024 * 1024) == expected


def test_small_videos_are_not_movies():
    assert understand.video_kind("Inception (2010).mp4", 10 * 1024 * 1024) is None


@pytest.mark.parametrize("name,expected", [
    ("setup_the_witcher_3_4.04_(12345).exe", True), ("FitGirl-Repack Elden Ring.iso", True),
    ("setup.exe", False), ("Plaza trip.zip", False), ("Codex notes.pdf", False), ("prune notes.exe", False),
])
def test_game_installer_files(name, expected):
    assert understand.is_game_installer_file(name) is expected


@pytest.mark.parametrize("name,stats,expected", [
    ("Elden Ring [FitGirl Repack]", {"kinds": {"other": 9}, "top_names": ["setup.exe", "fg-01.bin"], "parts": 1}, "game_installer"),
    ("GTA V", {"kinds": {"other": 9}, "top_names": ["setup.exe", "_Redist", "data1.bin"], "parts": 1}, "game_installer"),
    ("Plaza trip", {"kinds": {"photos": 9}, "top_names": ["a.jpg"]}, "album"),
    ("Python Bootcamp", {"kinds": {"videos": 9}, "video_names": ["01 intro.mp4", "02 vars.mp4"]}, "course"),
    ("Interstellar (2014)", {"kinds": {"videos": 9}, "video_names": ["Interstellar.2014.1080p.mkv"]}, "movie"),
    ("Dark Season 1", {"kinds": {"videos": 9}, "video_names": ["Dark.S01E01.mkv", "Dark.S01E02.mkv"]}, "tv"),
    ("Goa 2023", {"kinds": {"videos": 9}, "video_names": ["VID_1.mp4", "VID_2.mp4"]}, "mixed"),
    ("Old songs", {"kinds": {"music": 9}}, "music"),
    ("Tax papers", {"kinds": {"documents": 9}}, "documents"),
])
def test_folder_types(name, stats, expected):
    assert understand.folder_type(name, stats) == expected


# -- scanning ----------------------------------------------------------------

def test_deep_check_of_a_drive_root(fake_windows, root, monkeypatch):
    D = root / "D"
    age(write(D / "Movies dump" / "Interstellar.2014.1080p.BluRay.mkv", b"v" * 5000), 40)
    age(write(D / "Elden Ring [FitGirl Repack]" / "setup.exe", b"x"), 40)
    write(D / "Elden Ring [FitGirl Repack]" / "fg-01.bin", b"b")
    age(write(D / "Games" / "Witcher" / "witcher3.exe", b"x"), 40)
    write(D / "Games" / "Witcher" / "engine.dll", b"x")
    age(write(D / "Program Files" / "App" / "a.txt", b"x"), 40)
    age(write(D / "My Files" / "Photos" / "old.jpg", b"x"), 40)
    age(write(D / "random.pdf", b"x"), 40)
    age(write(D / "ffmpeg" / "bin" / "ffmpeg.exe", b"x"), 40)
    age(write(D / "tools2" / "notes.txt", b"x"), 40)
    monkeypatch.setenv("PATH", str(D / "tools2"))
    srcs = [{"name": "D:", "path": str(D), "kind": "drive"}]
    items, left = walk.collect(srcs, skip=[str(D / "My Files")])
    by = {i["name"]: i for i in items}
    assert by["Movies dump"]["folder_type"] == "movie"
    assert by["Elden Ring [FitGirl Repack]"]["folder_type"] == "game_installer"
    assert by["random.pdf"]["kind"] == "documents"
    assert "Games" not in by and "Program Files" not in by and "My Files" not in by
    assert "ffmpeg" not in by and "tools2" not in by
    assert any(l["path"].endswith("Games") and "installed" in l["reason"] for l in left)


def test_loose_movies_tv_and_game_setups(fake_windows, root, monkeypatch):
    monkeypatch.setattr(understand, "video_kind", lambda n, s=0: (
        {"kind": "tv", "show": "Dark"} if "S01E" in n else {"kind": "movies", "title": "Inception"} if "2010" in n else None))
    walk.video_kind = understand.video_kind
    dl = fake_windows.downloads
    for n in ("Dark.S01E01.mkv", "Inception.2010.mkv", "VID_1.mp4", "setup_witcher_3_(123).exe"):
        age(write(dl / n, b"x"), 40)
    items, _ = walk.collect([{"name": "Downloads", "path": str(dl), "kind": "library"}])
    kinds = {i["name"]: (i["kind"], i.get("show")) for i in items}
    assert kinds["Dark.S01E01.mkv"] == ("tv", "Dark")
    assert kinds["Inception.2010.mkv"][0] == "movies"
    assert kinds["VID_1.mp4"][0] == "videos"
    assert kinds["setup_witcher_3_(123).exe"][0] == "game_installers"


def test_category_folders_are_opened_up(fake_windows, root):
    D = root / "D"
    age(write(D / "Movies" / "Interstellar (2014)" / "Interstellar.2014.1080p.mkv", b"v"), 40)
    age(write(D / "Movies" / "Up (2009).mkv", b"v"), 40)
    items, _ = walk.collect([{"name": "D:", "path": str(D), "kind": "drive"}])
    names = {i["name"]: i.get("folder_type") for i in items}
    assert names["Interstellar (2014)"] == "movie" and "Up (2009).mkv" in names and "Movies" not in names


def test_private_folder_is_one_item_and_fenced(fake_windows):
    docs = fake_windows.documents
    age(write(docs / "Secret" / "a.jpg", b"x"), 40)
    age(write(docs / "Other" / "b.pdf", b"x"), 40)
    items, _ = walk.collect([{"name": "Documents", "path": str(docs), "kind": "library"}],
                            private=[str(docs / "Secret")])
    names = [(i["name"], i.get("folder_type")) for i in items]
    assert names.count(("Secret", "private")) == 1 and ("Other", "documents") in names


# -- planning ----------------------------------------------------------------

@pytest.fixture
def drives(root, fake_windows):
    for n in ("D", "E", "F"):
        (root / n).mkdir(exist_ok=True)
    big = 500 * 1024 ** 3
    return [{"root": str(fake_windows.c), "role": "system", "free": big, "total": big, "label": "C:"},
            {"root": str(root / "D"), "role": "games", "free": big, "total": big, "label": "D:"},
            {"root": str(root / "E"), "role": "files", "free": big, "total": big, "label": "E:"}]


def unit(path, ftype, kind="other", source="Downloads"):
    t = time.time() - 100 * DAY
    return {"path": str(path), "name": Path(path).name, "size": 10, "mtime": t, "date": t, "kind": kind,
            "source": source, "source_root": str(Path(path).parent), "unit": True, "file_count": 2,
            "folder_type": ftype}


def test_folders_go_where_they_belong(fake_windows, drives, root):
    dl = fake_windows.downloads
    items = [unit(dl / "Elden Ring", "game_installer"), unit(dl / "Interstellar", "movie", "videos"),
             unit(dl / "Dark", "tv", "videos"), unit(dl / "Goa", "album", "photos"),
             unit(dl / "Bootcamp", "course", "videos"), unit(dl / "Secret", "private", source="Private")]
    s = cfg.resolve({"rules": [{"name": "recycle images", "when": {"kinds": ["photos"]}, "then": {"action": "recycle"}}]})
    p = planner.build_plan(items, drives, s, str(fake_windows.home), time.time())
    dst = {Path(o["src"]).name: o["dst"] for o in p["ops"]}
    acts = {Path(o["src"]).name: o["action"] for o in p["ops"]}
    D, E = root / "D" / "My Files", root / "E" / "My Files"
    assert dst["Elden Ring"] == str(D / "Game installers" / "Elden Ring")      # games drive
    assert dst["Interstellar"] == str(E / "Movies" / "Interstellar")
    assert dst["Dark"] == str(E / "TV Shows" / "Dark")
    assert dst["Bootcamp"] == str(E / "Courses" / "Bootcamp")
    assert dst["Secret"] == str(E / "Private" / "Secret")
    assert acts["Secret"] == "move"           # no rule (not even "recycle") touches a private folder
    assert acts["Goa"] == "recycle"           # rules still apply to everything else


def test_loose_tv_and_movies_layouts(fake_windows, drives, root):
    t = time.time() - 100 * DAY
    dl = fake_windows.downloads
    items = [{"path": str(dl / "Dark.S01E01.mkv"), "name": "Dark.S01E01.mkv", "size": 5, "mtime": t, "date": t,
              "kind": "tv", "show": "Dark", "source": "Downloads", "unit": False},
             {"path": str(dl / "Inception.2010.mkv"), "name": "Inception.2010.mkv", "size": 5, "mtime": t, "date": t,
              "kind": "movies", "title": "Inception", "source": "Downloads", "unit": False},
             {"path": str(dl / "setup_x_(1).exe"), "name": "setup_x_(1).exe", "size": 5, "mtime": t, "date": t,
              "kind": "game_installers", "source": "Downloads", "unit": False}]
    p = planner.build_plan(items, drives, cfg.resolve(None), str(fake_windows.home), time.time())
    dst = {o["name"]: o["dst"] for o in p["ops"]}
    assert dst["Dark.S01E01.mkv"] == str(root / "E" / "My Files" / "TV Shows" / "Dark" / "Dark.S01E01.mkv")
    assert dst["Inception.2010.mkv"] == str(root / "E" / "My Files" / "Movies" / "Inception.2010.mkv")
    assert dst["setup_x_(1).exe"] == str(root / "D" / "My Files" / "Game installers" / "setup_x_(1).exe")


def test_game_installers_fall_back_to_files_drive(fake_windows, root):
    (root / "E").mkdir(exist_ok=True)
    big = 500 * 1024 ** 3
    ds = [{"root": str(fake_windows.c), "role": "system", "free": big, "total": big},
          {"root": str(root / "E"), "role": "files", "free": big, "total": big}]
    p = planner.build_plan([unit(fake_windows.downloads / "GTA", "game_installer")], ds, cfg.resolve(None),
                           str(fake_windows.home), time.time())
    assert p["ops"][0]["dst"] == str(root / "E" / "My Files" / "Game installers" / "GTA")


# -- private area ------------------------------------------------------------

def test_private_marker_hides_from_search_and_make_room(root):
    priv = root / "E" / "My Files" / "Private"
    write(priv / "Secret" / "a.mp4", b"x")
    private_area.mark(str(priv))
    assert private_area.is_private(str(priv / "Secret" / "a.mp4"))
    assert not private_area.is_private(str(root / "E"))
    from content_search import rules

    class E:
        name = "Private"; path = str(priv)
        def is_symlink(self): return False
        def stat(self, follow_symlinks=False): return os.stat(priv)
        def is_dir(self, follow_symlinks=False): return True
    assert rules.skip_dir(E(), [])


def test_private_run_marks_folder(db, fake_windows, root):
    src = write(fake_windows.documents / "Secret" / "a.jpg", b"x").parent
    dst = root / "E" / "My Files" / "Private" / "Secret"
    r = executor.Runner(database_conn(db))
    r.start([{"action": "move", "src": str(src), "dst": str(dst), "size": 1, "mtime": None, "unit": True,
              "source_root": str(fake_windows.documents), "folder_type": "private"}], {})
    r.wait(10)
    assert (dst / "a.jpg").exists() and (dst.parent / private_area.MARKER).exists()


def database_conn(db):
    return db.get_connection


# -- moving Windows' folders ---------------------------------------------------

@pytest.fixture
def fake_known(monkeypatch, fake_windows):
    where = {"Documents": str(fake_windows.documents), "Downloads": str(fake_windows.downloads)}
    monkeypatch.setitem(known_folders.backend, "get", lambda n: where.get(n))
    monkeypatch.setitem(known_folders.backend, "set", lambda n, p: where.__setitem__(n, p))
    return where


def test_describe_windows_folders(fake_windows, root, fake_known):
    files = {"root": str(root / "E")}
    out = {f["name"]: f for f in known_folders.describe(files, str(fake_windows.c), "My Files", None)}
    assert out["Documents"]["can_move"] and out["Documents"]["target"] == str(root / "E" / "My Files" / "Documents")
    assert out["Pictures"]["reason"] == "not found"
    od = known_folders.describe(files, str(fake_windows.c), "My Files", str(fake_windows.home))
    assert "OneDrive" in {f["name"]: f for f in od}["Documents"]["reason"]
    assert not known_folders.describe(None, str(fake_windows.c), "My Files", None)[0]["can_move"]


def test_move_windows_folder_and_undo(db, fake_windows, root, fake_known):
    docs = fake_windows.documents
    write(docs / "cv.docx", b"cv")
    write(docs / "Tax" / "2024.pdf", b"t")
    write(docs / "desktop.ini", b"ini")
    target = root / "E" / "My Files" / "Documents"
    write(target / "Tax" / "older.pdf", b"o")          # a clash: never mixed or replaced
    folders = known_folders.describe({"root": str(root / "E")}, str(fake_windows.c), "My Files", None)
    p = known_folders.plan([f for f in folders if f["name"] == "Documents"])
    assert p["items"] == 2 and p["ops"][-1]["action"] == "relocate"
    r = executor.Runner(db.get_connection)
    run_id = r.start(p["ops"], {}, remove_empty=False)
    r.wait(10)
    assert r.state["state"] == "done" and r.state.get("relocated") == 1
    assert fake_known["Documents"] == str(target)
    assert (target / "cv.docx").exists() and (target / "Tax (2)" / "2024.pdf").exists()
    assert (target / "Tax" / "older.pdf").exists() and (docs / "desktop.ini").exists()

    r.undo(run_id)
    r.wait(10)
    assert fake_known["Documents"] == str(docs)
    assert (docs / "cv.docx").exists() and (docs / "Tax" / "2024.pdf").exists()
    assert (target / "Tax" / "older.pdf").exists()


def test_location_unchanged_when_something_is_in_use(db, fake_windows, root, fake_known, monkeypatch):
    docs = fake_windows.documents
    write(docs / "a.docx", b"a")
    write(docs / "mail.pst", b"p")
    real = executor.move_file

    def busy(src, dst):
        if src.endswith(".pst"):
            raise PermissionError("in use by Outlook")
        return real(src, dst)
    monkeypatch.setattr(executor, "move_file", busy)
    folders = known_folders.describe({"root": str(root / "E")}, str(fake_windows.c), "My Files", None)
    p = known_folders.plan([f for f in folders if f["name"] == "Documents"])
    r = executor.Runner(db.get_connection)
    r.start(p["ops"], {}, remove_empty=False)
    r.wait(10)
    assert fake_known["Documents"] == str(docs)          # location not changed
    assert any("in use" in e for e in r.state["errors"])


# -- API ---------------------------------------------------------------------

@pytest.fixture
def client(db, fake_windows, root, monkeypatch):
    from fastapi.testclient import TestClient
    import content_search.api as cs
    import main
    import organiser.api as oapi
    for n in ("D", "E"):
        (root / n).mkdir(exist_ok=True)
    big = 500 * 1024 ** 3
    drives = [{"path": str(fake_windows.c), "total_bytes": big, "free_bytes": big, "label": "C:"},
              {"path": str(root / "D"), "total_bytes": 2 * big, "free_bytes": big, "label": "D:"},
              {"path": str(root / "E"), "total_bytes": big, "free_bytes": big, "label": "E:"}]
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    monkeypatch.setattr(cs, "_service", None)
    monkeypatch.setattr(oapi, "list_drives", lambda: drives)
    monkeypatch.setattr("scanner.list_drives", lambda: drives)
    monkeypatch.setattr(oapi, "_games", lambda: [])
    monkeypatch.setattr(oapi, "_system_root", lambda: str(fake_windows.c))
    oapi._runner = None
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c


def test_api_deep_custom_private(client, fake_windows, root):
    import organiser.api as oapi
    age(write(root / "D" / "Old stuff" / "Interstellar.2014.1080p.mkv", b"v"), 40)
    age(write(root / "E" / "Downloads 2019" / "fg-01.bin", b"b"), 40)
    age(write(root / "E" / "Downloads 2019" / "setup.exe", b"s"), 40)
    age(write(fake_windows.documents / "Secret" / "x.jpg", b"x"), 40)
    custom = age(write(fake_windows.home / "Stuff" / "notes.pdf", b"n"), 40).parent
    settings = {"scan": {"mode": "deep", "folders": [str(custom)]}, "private_folders": [str(fake_windows.documents / "Secret")]}
    p = client.post("/organiser/plan", headers=AUTH, json={"settings": settings}).json()
    dst = {Path(o["src"]).name: (o["dst"], o.get("folder_type")) for o in p["preview"]}
    assert dst["Old stuff"] == (str(root / "E" / "My Files" / "Movies" / "Old stuff"), "movie")
    assert dst["Downloads 2019"][1] == "game_installer"
    assert dst["Secret"] == (str(root / "E" / "My Files" / "Private" / "Secret"), "private")
    assert Path(dst["notes.pdf"][0]).parts[-3:-1] == ("Documents", "PDFs")
    r = client.post("/organiser/apply", headers=AUTH, json={"plan_id": p["plan_id"], "confirm": True}).json()
    oapi._runner.wait(10)
    assert (root / "E" / "My Files" / "Private" / private_area.MARKER).exists()
    assert (root / "E" / "My Files" / "Movies" / "Old stuff").is_dir()


def test_api_system_drive_and_windows_folders(client, fake_windows, root, monkeypatch):
    import organiser.api as oapi
    write(fake_windows.downloads / "big.bin", b"x" * 1000)
    rep = client.get("/organiser/system-drive", headers=AUTH).json()
    assert rep["root"] == str(fake_windows.c) and any(f["name"] == "Downloads" and f["bytes"] >= 1000 for f in rep["folders"])
    where = {"Downloads": str(fake_windows.downloads)}
    monkeypatch.setitem(known_folders.backend, "get", lambda n: where.get(n))
    monkeypatch.setitem(known_folders.backend, "set", lambda n, p: where.__setitem__(n, p))
    wf = {f["name"]: f for f in client.get("/organiser/windows-folders", headers=AUTH).json()["folders"]}
    assert wf["Downloads"]["can_move"]
    plan_ = client.post("/organiser/windows-folders/plan", headers=AUTH, json={"names": ["Downloads"]}).json()
    assert plan_["items"] == 1
    assert client.post("/organiser/windows-folders/move", headers=AUTH, json={"names": ["Downloads"]}).status_code == 400
    client.post("/organiser/windows-folders/move", headers=AUTH, json={"names": ["Downloads"], "confirm": True})
    oapi._runner.wait(10)
    assert where["Downloads"] == str(root / "E" / "My Files" / "Downloads")
    assert (root / "E" / "My Files" / "Downloads" / "big.bin").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows known folders")
def test_reads_real_windows_folders():
    # Read only: never changes where Windows keeps anything on the test machine.
    docs = known_folders.current("Documents")
    downloads = known_folders.current("Downloads")
    assert docs and os.path.isabs(docs) and downloads and os.path.isabs(downloads)


@pytest.mark.skipif(os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true",
                    reason="changes the real Windows Downloads location: only on throwaway CI machines")
def test_real_windows_downloads_move_and_undo(db, root):
    """The real thing, on GitHub's disposable Windows runner: move Downloads,
    check Windows reports the new place, undo, check it is back."""
    import database
    original = known_folders.current("Downloads")
    assert original and os.path.isdir(original)
    marker = os.path.join(original, "adukku-ci-marker.txt")
    with open(marker, "w") as f:
        f.write("ci")
    system_root = os.path.splitdrive(original)[0] + "\\"
    try:
        folders = known_folders.describe({"root": str(root)}, system_root, "My Files", None)
        dl = [f for f in folders if f["name"] == "Downloads"]
        assert dl and dl[0]["can_move"], dl
        p = known_folders.plan(dl)
        r = executor.Runner(database.get_connection)
        run_id = r.start(p["ops"], {}, remove_empty=False)
        r.wait(60)
        new = str(root / "My Files" / "Downloads")
        assert r.state.get("relocated") == 1, r.state
        assert os.path.normcase(known_folders.current("Downloads")) == os.path.normcase(new)
        assert os.path.exists(os.path.join(new, "adukku-ci-marker.txt"))
        r.undo(run_id)
        r.wait(60)
        assert os.path.normcase(known_folders.current("Downloads")) == os.path.normcase(original)
        assert os.path.exists(marker)
    finally:
        if os.path.normcase(known_folders.current("Downloads") or "") != os.path.normcase(original):
            known_folders.set_location("Downloads", original)
        if os.path.exists(marker):
            os.remove(marker)
