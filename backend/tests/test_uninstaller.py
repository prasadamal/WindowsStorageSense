import sys

import pytest

import uninstaller as un
from helpers import write


def test_name_keys_never_include_generic_vendor_words():
    keys = un.leftover_name_keys("Microsoft Teams")
    assert keys == {"microsoftteams"}
    vendors = un.vendor_folder_keys("Microsoft Teams", "Microsoft Corporation")
    assert "microsoft" in vendors
    assert un.nested_name_keys("Microsoft Teams", vendors) == {"microsoftteams", "teams"}


def test_name_keys_strip_versions_and_arch():
    assert "7zip" in un.leftover_name_keys("7-Zip 23.01 (x64)")
    assert "notepad" in un.leftover_name_keys("Notepad++ (64-bit x64)")


def test_publisher_finds_vendor_nested_folder(fake_windows):
    nested = write(fake_windows.local / "Acme Software" / "Rocket" / "cfg") .parent
    write(fake_windows.local / "Acme Software" / "OtherTool" / "cfg")
    assert un.find_leftovers("Rocket")["leftover_files"] == []
    found = {f["path"] for f in un.find_leftovers("Rocket", publisher="Acme Software Inc.")["leftover_files"]}
    assert found == {str(nested)}


@pytest.fixture(autouse=True)
def no_real_registry(monkeypatch):
    # Never consult the machine's real registry (CI runs on Windows).
    monkeypatch.setattr(un, "_find_registered_app", lambda name: None)
    monkeypatch.setattr(un, "_registry_leftovers", lambda keys: [])


@pytest.fixture
def appdata(fake_windows):
    a, l, pd = fake_windows.appdata, fake_windows.local, fake_windows.programdata
    for p in (a / "Microsoft" / "Teams" / "x.json", a / "Microsoft" / "Credentials" / "c",
              l / "Microsoft" / "Edge" / "x", a / "Spotify" / "prefs", l / "Spotify" / "Data" / "d",
              a / "Google" / "Chrome" / "x", pd / "Microsoft" / "Windows" / "x",
              a / "SpotifyHelperTool" / "x"):
        write(p)
    return fake_windows


def test_microsoft_app_never_offers_shared_microsoft_folders(appdata):
    found = {f["path"] for f in un.find_leftovers("Microsoft Teams")["leftover_files"]}
    assert found == {str(appdata.appdata / "Microsoft" / "Teams")}


def test_exact_name_matches_only(appdata):
    found = {f["path"] for f in un.find_leftovers("Spotify")["leftover_files"]}
    assert found == {str(appdata.appdata / "Spotify"), str(appdata.local / "Spotify")}


def test_install_folder_only_if_its_name_matches(appdata, root):
    games = root / "D" / "Games"
    write(games / "OtherGame" / "game.exe")
    found = {f["path"] for f in un.find_leftovers("Spotify", str(games))["leftover_files"]}
    assert str(games) not in found
    own = root / "D" / "Apps" / "Spotify"
    write(own / "Spotify.exe")
    found = {f["path"] for f in un.find_leftovers("Spotify", str(own))["leftover_files"]}
    assert str(own) in found


def test_delete_leftovers_only_removes_detected_paths(appdata, fake_bin):
    teams = appdata.appdata / "Microsoft" / "Teams"
    shared = appdata.appdata / "Microsoft"
    result = un.delete_leftovers("Microsoft Teams", [str(teams), str(shared),
                                                     str(appdata.appdata / "Google")])
    assert result["deleted_count"] == 1 and not teams.exists()
    assert shared.exists() and (appdata.appdata / "Google").exists()


def test_delete_leftovers_dry_run(appdata, fake_bin):
    teams = appdata.appdata / "Microsoft" / "Teams"
    result = un.delete_leftovers("Microsoft Teams", [str(teams)], dry_run=True)
    assert result["deleted_count"] == 1 and teams.exists() and fake_bin.received == []


def test_msi_modify_is_turned_into_uninstall():
    assert un.normalize_uninstall_command("MsiExec.exe /I{1234-ABCD}") == "MsiExec.exe /X{1234-ABCD}"
    assert un.normalize_uninstall_command('"C:\\App\\unins000.exe" /SILENT') == '"C:\\App\\unins000.exe" /SILENT'


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows guard")
def test_uninstall_unavailable_off_windows():
    assert un.uninstall_app("Anything")["success"] is False


def test_still_installed_app_leftovers_are_not_deleted(appdata, fake_bin, monkeypatch):
    monkeypatch.setattr(un, "_find_registered_app",
                        lambda name: {"publisher": "", "install_location": ""})
    spotify = appdata.appdata / "Spotify"
    result = un.delete_leftovers("Spotify", [str(spotify)])
    assert result["deleted_count"] == 0 and spotify.exists()
