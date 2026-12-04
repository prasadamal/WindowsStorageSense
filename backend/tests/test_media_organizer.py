import pytest

import media_organizer as mo
from helpers import write


@pytest.fixture
def libs(fake_windows, monkeypatch):
    h = fake_windows.home
    paths = {"Music": h / "Music", "Videos": h / "Videos", "Pictures": h / "Pictures"}
    monkeypatch.setattr(mo, "LIBRARY_PATHS", paths)
    return paths


def test_only_the_users_own_media_is_moved(fake_windows, libs):
    w = fake_windows
    photo = write(w.documents / "trip" / "beach.jpg")
    song = write(w.downloads / "song.mp3")
    app_icon = write(w.local / "SomeApp" / "logo.png")              # app data
    game_clip = write(w.c / "Games" / "steamapps" / "intro.mp4")    # game library
    repo_img = write(w.documents / "proj" / ".git" / "x.png")       # hidden tree
    pkg_img = write(w.documents / "proj" / "node_modules" / "a.png")
    sys_wav = write(w.windir / "Media" / "chimes.wav")
    prog_png = write(w.program_files / "App" / "splash.png")

    result = mo.organize_media([str(w.c)])

    assert not photo.exists() and (libs["Pictures"] / "beach.jpg").exists()
    assert not song.exists() and (libs["Music"] / "song.mp3").exists()
    for untouched in (app_icon, game_clip, repo_img, pkg_img, sys_wav, prog_png):
        assert untouched.exists(), untouched
    assert sum(r["moved"] for r in result["results"].values()) == 2


def test_typescript_and_icons_are_not_media(fake_windows, libs):
    src = fake_windows.documents / "site"
    files = [write(src / "app.ts"), write(src / "favicon.ico"), write(src / "logo.svg")]
    found = mo._scan_for_media([str(src)])
    assert all(not v for v in found.values())
    mo.organize_media([str(src)])
    assert all(f.exists() for f in files)


def test_scan_roots_inside_app_or_system_folders_are_refused(fake_windows, libs):
    w = fake_windows
    write(w.local / "SomeApp" / "logo.png")
    write(w.program_files / "App" / "splash.png")
    for root in (w.local / "SomeApp", w.local, w.program_files, w.windir):
        found = mo._scan_for_media([str(root)])
        assert all(not v for v in found.values()), root


def test_dry_run_touches_nothing(fake_windows, libs):
    photo = write(fake_windows.home / "Desktop" / "a.jpg")
    result = mo.organize_media([str(fake_windows.home / "Desktop")], dry_run=True)
    assert photo.exists()
    assert not (libs["Pictures"] / "a.jpg").exists()
    ops = result["results"]["Pictures"]["operations"]
    assert ops and ops[0]["from"] == str(photo)


def test_name_collision_keeps_both_files(fake_windows, libs):
    existing = write(libs["Pictures"] / "a.jpg", b"already here")
    incoming = write(fake_windows.downloads / "a.jpg", b"a different photo")
    mo.organize_media([str(fake_windows.downloads)])
    assert existing.read_bytes() == b"already here"
    assert (libs["Pictures"] / "a (1).jpg").read_bytes() == b"a different photo"
    assert not incoming.exists()


def test_files_already_in_a_library_stay_put(fake_windows, libs):
    inside = write(libs["Pictures"] / "album" / "x.jpg")
    mo.organize_media([str(fake_windows.home)])
    assert inside.exists()
