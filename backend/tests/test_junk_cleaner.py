
import pytest

import junk_cleaner as jc
from helpers import age, write


@pytest.fixture
def not_admin(monkeypatch):
    monkeypatch.setattr(jc, "is_elevated", lambda: False)


def _cat(cats, cid):
    return next(c for c in cats if c["id"] == cid)


def test_user_temp_keeps_folder_and_recent_files(fake_windows, fake_bin, not_admin):
    old = age(write(fake_windows.temp / "old.tmp", b"o" * 100), 3)
    new = write(fake_windows.temp / "new.tmp", b"n" * 50)
    old_dir = fake_windows.temp / "old_installer"
    age(write(old_dir / "data.bin", b"d" * 10), 3)
    age(old_dir, 3)
    busy_dir = fake_windows.temp / "running_installer"
    age(write(busy_dir / "old.bin", b"b"), 5)
    write(busy_dir / "fresh.bin", b"f")  # touched now: whole folder is kept
    age(busy_dir, 5)

    cats = jc.scan_junk()
    temp = _cat(cats, "user_temp")
    assert temp["size_bytes"] == 110 and temp["item_count"] == 2 and temp["can_clean"]

    result = jc.delete_junk_categories(["user_temp"])
    assert result["moved_to_recycle_bin_bytes"] == 110
    assert fake_windows.temp.is_dir()  # the Temp folder itself survives
    assert not old.exists() and not old_dir.exists()
    assert new.exists() and busy_dir.exists()


def test_dry_run_reports_without_deleting(fake_windows, fake_bin, not_admin):
    f = write(fake_windows.local / "CrashDumps" / "app.dmp", b"x" * 64)
    result = jc.delete_junk_categories(["crash_dumps"], dry_run=True)
    assert result["dry_run"] and result["deleted_bytes"] == 64
    assert f.exists() and fake_bin.received == []


def test_admin_categories_need_elevation(fake_windows, fake_bin, not_admin):
    f = age(write(fake_windows.windir / "Temp" / "x.log", b"x" * 10), 3)
    cat = _cat(jc.scan_junk(), "windows_temp")
    assert cat["requires_admin"] and not cat["can_clean"]
    result = jc.delete_junk_categories(["windows_temp"])
    assert result["deleted_bytes"] == 0 and f.exists()
    assert any("administrator" in s for s in result["skipped"])


def test_admin_category_cleans_only_inside_its_folder(fake_windows, fake_bin, monkeypatch):
    monkeypatch.setattr(jc, "is_elevated", lambda: True)
    f = age(write(fake_windows.windir / "Temp" / "x.log", b"x" * 10), 3)
    system_file = write(fake_windows.windir / "System32" / "kernel32.dll")
    result = jc.delete_junk_categories(["windows_temp"])
    assert result["moved_to_recycle_bin_bytes"] == 10 and not f.exists()
    assert (fake_windows.windir / "Temp").is_dir() and system_file.exists()


def test_thumbnail_cache_only_matches_thumbcache_files(fake_windows, fake_bin, not_admin):
    explorer = fake_windows.local / "Microsoft" / "Windows" / "Explorer"
    thumb = write(explorer / "thumbcache_256.db", b"t" * 7)
    icon = write(explorer / "iconcache_32.db", b"i")
    jc.delete_junk_categories(["thumbnail_cache"])
    assert not thumb.exists() and icon.exists()


def test_browser_cache_sizes_are_not_double_counted(fake_windows, fake_bin, not_admin):
    ud = fake_windows.local / "Google" / "Chrome" / "User Data"
    write(ud / "Default" / "Cache" / "Cache_Data" / "f1", b"a" * 10)
    write(ud / "Default" / "Code Cache" / "js" / "f2", b"b" * 20)
    write(ud / "Profile 1" / "Cache" / "Cache_Data" / "f3", b"c" * 30)
    bookmarks = write(ud / "Default" / "Bookmarks", b"keep me")
    assert _cat(jc.scan_junk(), "chrome_cache")["size_bytes"] == 60
    result = jc.delete_junk_categories(["chrome_cache"])
    assert result["moved_to_recycle_bin_bytes"] == 60
    assert bookmarks.exists() and (ud / "Default" / "Cache").is_dir()


def test_windows_old_is_never_deleted(fake_windows, fake_bin, not_admin):
    old = write(fake_windows.c / "Windows.old" / "Windows" / "a.dll", b"x")
    cat = _cat(jc.scan_junk(), "windows_old")
    assert cat["exists"] and not cat["deletable"] and not cat["can_clean"]
    jc.delete_junk_categories(["windows_old"])
    assert old.exists()


def test_scan_without_session_does_not_touch_db(fake_windows, not_admin, db):
    jc.scan_junk(None)
    conn = db.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM junk_items").fetchone()[0] == 0
    conn.close()
