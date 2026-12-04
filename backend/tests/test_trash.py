import trash
from helpers import write


def test_dry_run_touches_nothing(fake_windows, fake_bin):
    f = write(fake_windows.documents / "big.bin", b"x" * 1000)
    result = trash.trash_paths([str(f)], dry_run=True)
    assert result["dry_run"] is True
    assert result["count"] == 1 and result["bytes"] == 1000
    assert f.exists() and fake_bin.received == []


def test_moves_to_bin_and_skips_protected_and_missing(fake_windows, fake_bin):
    a = write(fake_windows.documents / "a.txt", "aaa")
    d = fake_windows.downloads / "folder"
    write(d / "inner.txt", "12345")
    missing = fake_windows.documents / "gone.txt"
    protected = [str(fake_windows.documents), str(fake_windows.windir / "System32"),
                 str(fake_windows.home)]

    result = trash.trash_paths([str(a), str(d), str(a), str(missing)] + protected)

    assert result["count"] == 2
    assert result["bytes"] == 3 + 5
    assert not a.exists() and not d.exists()
    assert fake_windows.documents.exists() and fake_windows.windir.exists()
    assert len(result["skipped"]) == 1 + len(protected)


def test_extra_check_can_veto(fake_windows, fake_bin):
    a = write(fake_windows.documents / "keep.txt")
    result = trash.trash_paths([str(a)], check=lambda p: "nope")
    assert result["count"] == 0 and a.exists()
    assert result["skipped"] == [f"{a}: nope"]


def test_errors_are_reported(fake_windows, fake_bin):
    a = write(fake_windows.documents / "locked.txt")
    fake_bin.fail_on.add(str(a))
    result = trash.trash_paths([str(a)])
    assert result["count"] == 0 and len(result["errors"]) == 1 and a.exists()


def test_refuses_what_windows_would_delete_permanently(fake_windows, fake_bin, monkeypatch):
    a = write(fake_windows.documents / "on_usb.txt", b"x" * 10)
    monkeypatch.setattr(trash, "_volume_info", lambda p: (2, 10**12))  # DRIVE_REMOVABLE
    result = trash.trash_paths([str(a)])
    assert result["count"] == 0 and "no Recycle Bin" in result["skipped"][0] and a.exists()

    monkeypatch.setattr(trash, "_volume_info", lambda p: (3, 100))  # 10 bytes > 5% of 100
    result = trash.trash_paths([str(a)])
    assert result["count"] == 0 and "too large" in result["skipped"][0] and a.exists()
