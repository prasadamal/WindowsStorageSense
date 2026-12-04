"""
Shared fixtures.

Every test runs against a fake Windows-like folder layout (system folders,
user profile, AppData...) inside its own temp dir, selected through the same
environment variables the app reads on Windows. A fake Recycle Bin replaces
send2trash, so nothing ever touches the real system.
"""

import os
import shutil
import tempfile
import types
from pathlib import Path

import pytest

# Must be set before main.py / database.py are imported.
os.environ["APP_DATA_DIR"] = tempfile.mkdtemp(prefix="wss-appdata-")
os.environ["WSS_API_TOKEN"] = "test-token"

import database  # noqa: E402
import trash  # noqa: E402

TOKEN = "test-token"


@pytest.fixture
def root(tmp_path):
    # realpath: on Windows runners the temp dir is often an 8.3 short name.
    return Path(os.path.realpath(tmp_path))


@pytest.fixture
def fake_windows(root, monkeypatch):
    c = root / "C"
    home = c / "Users" / "alice"
    ns = types.SimpleNamespace(
        c=c,
        windir=c / "Windows",
        program_files=c / "Program Files",
        program_files_x86=c / "Program Files (x86)",
        programdata=c / "ProgramData",
        home=home,
        appdata=home / "AppData" / "Roaming",
        local=home / "AppData" / "Local",
        temp=home / "AppData" / "Local" / "Temp",
        documents=home / "Documents",
        downloads=home / "Downloads",
        pictures=home / "Pictures",
    )
    for p in (ns.windir / "System32", ns.program_files, ns.program_files_x86, ns.programdata,
              ns.appdata, ns.local, ns.temp, ns.documents, ns.downloads, ns.pictures,
              home / "Desktop", home / "Music", home / "Videos", home / "AppData" / "LocalLow"):
        p.mkdir(parents=True, exist_ok=True)
    env = {
        "SystemDrive": str(c),
        "SystemRoot": str(ns.windir),
        "ProgramFiles": str(ns.program_files),
        "ProgramFiles(x86)": str(ns.program_files_x86),
        "ProgramW6432": str(ns.program_files),
        "ProgramData": str(ns.programdata),
        "USERPROFILE": str(home),
        "APPDATA": str(ns.appdata),
        "LOCALAPPDATA": str(ns.local),
        "PUBLIC": str(c / "Users" / "Public"),
        "TEMP": str(ns.temp),
        "TMP": str(ns.temp),
        "OneDrive": str(home / "OneDrive"),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return ns


class FakeBin:
    def __init__(self, path: Path):
        self.path = path
        self.path.mkdir(parents=True, exist_ok=True)
        self.received: list[str] = []
        self.fail_on: set[str] = set()

    def __call__(self, p: str) -> None:
        if p in self.fail_on:
            raise OSError("The process cannot access the file because it is being used")
        target = self.path / f"{len(self.received)}_{os.path.basename(p)}"
        shutil.move(p, target)
        self.received.append(p)


@pytest.fixture
def fake_bin(root, monkeypatch):
    b = FakeBin(root / "_recycle_bin")
    monkeypatch.setattr(trash, "_send_to_trash", b)
    monkeypatch.setattr(trash, "_volume_info", lambda p: (None, None))
    return b


@pytest.fixture
def db(root, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", root / "_db" / "test.db")
    database.init_db()
    return database
