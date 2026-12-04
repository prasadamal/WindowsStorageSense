import pytest

import startup_manager as sm


class FakeKey:
    def __init__(self, reg, hive, path):
        self.reg, self.hive, self.path = reg, hive, path

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeWinreg:
    """Just enough of winreg for the startup manager."""
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = "HKCU", "HKLM"
    KEY_READ, KEY_SET_VALUE, KEY_WRITE = 1, 2, 4
    REG_SZ, REG_BINARY = 1, 3

    def __init__(self):
        self.keys: dict[tuple, dict] = {}
        self.denied_hives: set = set()

    def _k(self, hive, path):
        return (hive, path.lower())

    def OpenKey(self, hive, path, reserved=0, access=1):
        if isinstance(hive, FakeKey):
            hive, path = hive.hive, hive.path + "\\" + path
        if self._k(hive, path) not in self.keys:
            raise FileNotFoundError(path)
        return FakeKey(self, hive, path)

    def CreateKeyEx(self, hive, path, reserved=0, access=2):
        if hive in self.denied_hives:
            raise PermissionError("Access is denied")
        self.keys.setdefault(self._k(hive, path), {})
        return FakeKey(self, hive, path)

    def EnumValue(self, key, i):
        items = list(self.keys[self._k(key.hive, key.path)].items())
        if i >= len(items):
            raise OSError("no more")
        name, (value, vtype) = items[i]
        return name, value, vtype

    def QueryValueEx(self, key, name):
        vals = self.keys[self._k(key.hive, key.path)]
        if name not in vals:
            raise FileNotFoundError(name)
        return vals[name]

    def SetValueEx(self, key, name, reserved, vtype, value):
        self.keys[self._k(key.hive, key.path)][name] = (value, vtype)

    def DeleteValue(self, key, name):
        del self.keys[self._k(key.hive, key.path)][name]

    def set(self, hive, path, name, value, vtype=1):
        self.keys.setdefault(self._k(hive, path), {})[name] = (value, vtype)

    def get(self, hive, path, name):
        return self.keys.get(self._k(hive, path), {}).get(name)


@pytest.fixture
def reg(monkeypatch, db, fake_windows):
    fake = FakeWinreg()
    monkeypatch.setattr(sm, "winreg", fake)
    monkeypatch.setattr(sm, "HAS_WINREG", True)
    monkeypatch.setattr(sm, "_scheduled_task_items", lambda: [])
    return fake


def _find(items, name):
    return next(i for i in items if i["name"] == name)


def test_blob_roundtrip():
    assert sm.is_enabled_blob(sm.approved_blob(True))
    off = sm.approved_blob(False, now=1_700_000_000)
    assert len(off) == 12 and not sm.is_enabled_blob(off)
    assert sm.is_enabled_blob(bytes([0x06]) + bytes(11))
    assert not sm.is_enabled_blob(bytes([0x07]) + bytes(11))


def test_disable_keeps_run_entry_and_can_reenable(reg):
    reg.set("HKCU", sm.RUN_KEY, "Spotify", r'"C:\Spotify.exe" /min')
    sm.toggle_startup_item("Spotify", "HKCU", False)
    assert reg.get("HKCU", sm.RUN_KEY, "Spotify") is not None
    assert _find(sm.list_startup_items(), "Spotify")["enabled"] is False
    sm.toggle_startup_item("Spotify", "HKCU", True)
    assert _find(sm.list_startup_items(), "Spotify")["enabled"] is True


def test_items_disabled_by_old_version_are_listed_and_restorable(reg):
    reg.set("HKCU", sm.LEGACY_DISABLED_KEY, "OldApp", r"C:\old.exe")
    item = _find(sm.list_startup_items(), "OldApp")
    assert item["enabled"] is False and item["location"] == "HKCU_LEGACY"
    assert sm.toggle_startup_item("OldApp", "HKCU_LEGACY", True)["success"]
    assert reg.get("HKCU", sm.RUN_KEY, "OldApp")[0] == r"C:\old.exe"
    assert reg.get("HKCU", sm.LEGACY_DISABLED_KEY, "OldApp") is None
    assert _find(sm.list_startup_items(), "OldApp")["enabled"] is True


def test_hklm_needs_admin(reg):
    reg.set("HKLM", sm.RUN_KEY, "Driver", r"C:\drv.exe")
    reg.denied_hives.add("HKLM")
    r = sm.toggle_startup_item("Driver", None, False, source_path=f"HKLM\\{sm.RUN_KEY}")
    assert r["success"] is False and "Administrator" in r["error"]


def test_run_once_and_tasks_are_read_only(reg):
    reg.set("HKCU", sm.RUN_ONCE_KEY, "Setup", "setup.exe")
    assert _find(sm.list_startup_items(), "Setup")["toggleable"] is False
    assert sm.toggle_startup_item("Setup", "HKCU_RUNONCE", False)["success"] is False


def test_startup_folder_items_use_startup_approved(reg, fake_windows):
    folder = fake_windows.appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    folder.mkdir(parents=True)
    (folder / "Notes.lnk").write_bytes(b"lnk")
    (folder / "desktop.ini").write_bytes(b"ini")
    items = sm.list_startup_items()
    assert [i["name"] for i in items] == ["Notes.lnk"]
    sm.toggle_startup_item("Notes.lnk", "STARTUP_USER", False)
    assert (folder / "Notes.lnk").exists()
    assert _find(sm.list_startup_items(), "Notes.lnk")["enabled"] is False


def test_parse_schtasks_csv():
    out = (
        '"HostName","TaskName","Next Run Time","Status","Task To Run","Schedule Type","Scheduled Task State"\r\n'
        '"PC","\\Acme\\Updater","N/A","Ready","C:\\Acme\\upd.exe --flag a,b","At logon time","Enabled"\r\n'
        '"PC","\\Microsoft\\Windows\\Foo","N/A","Ready","foo.exe","At logon time","Enabled"\r\n'
        '"PC","\\Nightly","N/A","Ready","n.exe","Daily","Enabled"\r\n'
        '"HostName","TaskName","Next Run Time","Status","Task To Run","Schedule Type","Scheduled Task State"\r\n'
        '"PC","\\Off","N/A","Disabled","off.exe","At logon time","Disabled"\r\n'
    )
    items = sm.parse_schtasks_csv(out)
    assert [(i["name"], i["enabled"]) for i in items] == [("Updater", True), ("Off", False)]
    assert items[0]["command"] == "C:\\Acme\\upd.exe --flag a,b"
