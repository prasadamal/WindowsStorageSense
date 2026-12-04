import os
import sys

import pytest

import safety
from safety import check_modifiable, is_blocked_path, normalize, validate_file_name


@pytest.fixture
def win_env(monkeypatch):
    env = {
        "SystemDrive": "C:", "SystemRoot": r"C:\Windows",
        "ProgramFiles": r"C:\Program Files", "ProgramFiles(x86)": r"C:\Program Files (x86)",
        "ProgramW6432": r"C:\Program Files", "ProgramData": r"C:\ProgramData",
        "USERPROFILE": r"C:\Users\alice", "APPDATA": r"C:\Users\alice\AppData\Roaming",
        "LOCALAPPDATA": r"C:\Users\alice\AppData\Local", "PUBLIC": r"C:\Users\Public",
        "TEMP": r"C:\Users\alice\AppData\Local\Temp", "TMP": r"C:\Users\alice\AppData\Local\Temp",
        "OneDrive": r"C:\Users\alice\OneDrive", "APP_DATA_DIR": r"C:\Users\alice\AppData\Local\WindowsStorageSense",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_normalize():
    assert normalize("C:/Users/Alice/../Bob/") == r"c:\users\bob"
    assert normalize(r"\\?\C:\Windows\System32") == r"c:\windows\system32"
    assert normalize(r"\\?\UNC\server\share\x") == r"\\server\share\x"
    assert normalize("C:\\") == "c:\\"


@pytest.mark.parametrize("path", [
    r"C:\Windows",
    r"C:\Windows\System32\drivers\etc\hosts",
    r"c:/windows/explorer.exe",
    r"\\?\C:\Windows\notepad.exe",
    r"C:\Users\alice\..\..\Windows\win.ini",
    r"C:\Program Files\App\app.exe",
    r"C:\Program Files (x86)\App",
    r"D:\$Recycle.Bin\S-1-5-21\$R123.txt",
    r"E:\System Volume Information",
    r"C:\pagefile.sys",
    r"C:\Users\alice\AppData\Local\WindowsStorageSense\storage_sense.db",
])
def test_protected_trees_are_blocked(win_env, path):
    assert is_blocked_path(path), path


@pytest.mark.parametrize("path", [
    "C:\\", "C:", "D:\\", r"\\server\share",
    r"C:\Users", r"C:\Users\alice", r"C:\Users\alice\Documents", r"C:\Users\alice\Desktop",
    r"C:\Users\alice\AppData", r"C:\Users\alice\AppData\Roaming",
    r"C:\Users\alice\AppData\Roaming\Microsoft", r"C:\Users\alice\AppData\Local\Microsoft",
    r"C:\ProgramData", r"C:\ProgramData\Microsoft", r"C:\Users\alice\AppData\Local\Temp",
    r"C:\USERS\ALICE\DOCUMENTS\\",
])
def test_protected_locations_cannot_be_removed(win_env, path):
    assert is_blocked_path(path), path


@pytest.mark.parametrize("path", [
    r"C:\Users\alice\Documents\report.docx",
    r"C:\Users\alice\Downloads\setup.exe",
    r"C:\Users\alice\AppData\Roaming\Microsoft\Teams",
    r"C:\Users\alice\AppData\Local\Temp\old.tmp",
    r"C:\ProgramData\SomeApp",
    r"D:\Movies\film.mkv",
    r"C:\Windows.old",
])
def test_ordinary_paths_are_allowed(win_env, path):
    assert check_modifiable(path) is None, path


def test_relative_paths_are_rejected(win_env):
    assert check_modifiable("report.docx") == "not an absolute path"
    assert check_modifiable(r"C:relative\file") == "not an absolute path"
    assert check_modifiable("") == "not an absolute path"


def test_allow_inside_opens_only_the_contents(win_env):
    allow = [r"C:\Windows\Temp"]
    assert check_modifiable(r"C:\Windows\Temp\setup.log", allow_inside=allow) is None
    assert check_modifiable(r"C:\Windows\Temp", allow_inside=allow) is not None
    assert check_modifiable(r"C:\Windows\Temp\..\System32\x.dll", allow_inside=allow) is not None
    assert check_modifiable(r"C:\Windows\System32\x.dll", allow_inside=allow) is not None


def test_destination_checks(win_env):
    assert safety.check_destination(r"C:\Windows\System32") is not None
    assert safety.check_destination(r"C:\Users\alice\Documents") is None


@pytest.mark.skipif(sys.platform == "win32", reason="symlink creation needs privileges on Windows")
def test_symlink_into_protected_tree_is_blocked(fake_windows):
    target = fake_windows.windir / "System32"
    link = fake_windows.documents / "innocent"
    os.symlink(target, link)
    assert is_blocked_path(str(link / "kernel32.dll"))


@pytest.mark.parametrize("name,ok", [
    ("report.docx", True), ("New folder", True),
    ("", False), ("..", False), (r"..\..\Windows", False), ("a/b", False),
    ("CON", False), ("nul.txt", False), ("trailing.", False), ("what?", False),
])
def test_validate_file_name(name, ok):
    assert (validate_file_name(name) is None) == ok
