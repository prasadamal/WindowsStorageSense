import pytest

import file_explorer as fe
from helpers import write


@pytest.mark.parametrize("name", [r"..\..\Windows\evil", "../escape", "a/b", "CON", ""])
def test_create_folder_rejects_bad_names(fake_windows, name):
    with pytest.raises(PermissionError):
        fe.create_folder(str(fake_windows.documents), name)


def test_create_folder_inside_protected_tree_refused(fake_windows):
    with pytest.raises(PermissionError):
        fe.create_folder(str(fake_windows.windir), "x")


def test_rename_cannot_move_or_overwrite(fake_windows):
    a = write(fake_windows.documents / "a.txt")
    write(fake_windows.documents / "b.txt")
    with pytest.raises(PermissionError):
        fe.rename_item(str(a), r"..\a.txt")
    with pytest.raises(PermissionError):
        fe.rename_item(str(a), "b.txt")
    with pytest.raises(PermissionError):
        fe.rename_item(str(fake_windows.documents), "Docs")  # library folder itself
    fe.rename_item(str(a), "c.txt")
    assert (fake_windows.documents / "c.txt").exists()


def test_move_guards(fake_windows):
    folder = fake_windows.documents / "proj"
    write(folder / "x.txt")
    r = fe.move_items([str(folder)], str(folder / "sub"))
    assert r["moved"] == [] and r["errors"]
    (folder / "sub").mkdir()
    r = fe.move_items([str(folder)], str(folder / "sub"))
    assert r["moved"] == [] and "inside itself" in r["errors"][0]
    r = fe.move_items([str(folder / "x.txt")], str(fake_windows.windir))
    assert r["moved"] == [] and r["errors"]
    r = fe.move_items([str(fake_windows.pictures)], str(fake_windows.downloads))
    assert r["moved"] == [] and fake_windows.pictures.exists()


def test_move_and_copy_rename_on_collision(fake_windows):
    write(fake_windows.documents / "a.txt", "1")
    write(fake_windows.downloads / "a.txt", "2")
    r = fe.copy_items([str(fake_windows.documents / "a.txt")], str(fake_windows.downloads))
    assert r["copied"] and (fake_windows.downloads / "a (1).txt").read_text() == "1"
    r = fe.move_items([str(fake_windows.documents / "a.txt")], str(fake_windows.downloads))
    assert r["moved"] and (fake_windows.downloads / "a (2).txt").exists()
    assert (fake_windows.downloads / "a.txt").read_text() == "2"


def test_copy_folder_into_itself_refused(fake_windows):
    folder = fake_windows.documents / "proj"
    write(folder / "sub" / "x.txt")
    r = fe.copy_items([str(folder)], str(folder / "sub"))
    assert r["copied"] == [] and r["errors"]


def test_delete_items(fake_windows, fake_bin):
    a = write(fake_windows.documents / "a.txt")
    r = fe.delete_items([str(a), str(fake_windows.documents)], dry_run=True)
    assert r["deleted"] == [str(a)] and a.exists() and len(r["skipped"]) == 1
    r = fe.delete_items([str(a)])
    assert r["deleted"] == [str(a)] and not a.exists()
