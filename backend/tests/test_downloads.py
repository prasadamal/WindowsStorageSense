import pytest

import download_manager as dm
from helpers import age, write


@pytest.fixture
def downloads(fake_windows, monkeypatch):
    monkeypatch.setattr(dm, "DOWNLOADS_PATH", fake_windows.downloads)
    return fake_windows.downloads


def test_delete_stale_dry_run_and_real(downloads, fake_bin):
    old = age(write(downloads / "old.zip", b"x" * 10), 120)
    new = write(downloads / "new.pdf", b"y")
    preview = dm.delete_stale_downloads(90, dry_run=True)
    assert preview["deleted_count"] == 1 and preview["bytes_freed"] == 10 and old.exists()
    result = dm.delete_stale_downloads(90)
    assert result["deleted_count"] == 1 and not old.exists() and new.exists()
    assert downloads.is_dir()


def test_zero_days_is_rejected(downloads, fake_bin):
    write(downloads / "today.txt")
    assert "error" in dm.delete_stale_downloads(0)
    assert fake_bin.received == []


def test_organize_dry_run(downloads):
    f = write(downloads / "photo.jpg")
    write(downloads / "Images" / "photo.jpg")
    preview = dm.organize_downloads(dry_run=True)
    assert preview["files_moved"] == 1 and f.exists()
    assert preview["operations"][0]["to"].endswith("photo (1).jpg")
    dm.organize_downloads()
    assert (downloads / "Images" / "photo (1).jpg").exists() and not f.exists()
