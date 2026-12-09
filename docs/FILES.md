# Files: Adukku's file browser

Open **Files** in the sidebar. It does what File Explorer does, plus a few safety nets.

## Getting around

- **Tabs:** `Ctrl+T` opens a new tab, `Ctrl+W` closes one, and the middle mouse button also closes a tab. Your tabs are still there next time.
- **Back and forward:** the arrows, or `Alt+Left` / `Alt+Right`. `Alt+Up` or `Backspace` goes up one folder.
- **Address bar:** click the empty part of the path, or press `Ctrl+L`, and type or paste a folder path.
- **Left side:** Quick access, every drive with its free space, and the Recycle Bin.
- **Sorting:** click a column (Name, Modified, Type, Size). Folders always come first, and "file 2" comes before "file 10".
- **Views:** Details, or Pictures (previews of photos and videos).
- **Hidden items:** these are hidden by default. The status bar shows how many, and the eye button shows them.

## Selecting

- Click selects one item, `Ctrl+click` adds or removes one, and `Shift+click` selects a range.
- `Ctrl+A` selects everything. The arrow keys move the selection, and `Shift`+arrow extends it.
- The status bar shows how many items are selected and their total size.

## Copy, move, delete

- `Ctrl+C`, `Ctrl+X`, `Ctrl+V` work as usual, and **also between Adukku and File Explorer** on Windows: copy in one, paste in the other.
- **Drag and drop:** drop items on a folder, a drive, a Quick access entry or a part of the path.
  - On the same drive, dragging **moves**. To another drive, it **copies**.
  - Hold `Ctrl` to copy, or `Shift` to move.
  - You can drag into File Explorer, your e-mail, or WhatsApp Desktop, and drop files from them into Adukku.
- **Progress:** big copies show speed and time left, with **Pause** and **Stop**. Stopping leaves no half-copied files.
- **Same name already there?** Adukku asks once:
  - **Keep both** adds "(1)" to the new name.
  - **Replace** sends the old one to the Recycle Bin. For folders, Replace merges them like File Explorer does.
  - **Skip** leaves those items alone.
- **Moving to another drive:** the original is deleted only after the copy has been checked byte for byte.
- **Delete** sends items to the Recycle Bin. Nothing is deleted for good.
- **Undo (`Ctrl+Z`):** undoes the last rename, new folder, copy, move or delete. A delete is undone by putting the item back from the Recycle Bin.

## Recycle Bin

Shows what you deleted, where it came from, and when.

- **Put back** returns items to their old folder. If that name is taken, the restored item gets "(1)" added; nothing is replaced.
- Emptying the bin is left to Windows on purpose.

## Right-click

- **Open:** in Adukku's viewer, or with the usual app.
- **Open in new tab**, **Show in File Explorer**.
- **Cut**, **Copy**, **Paste into this folder**, **Copy path**.
- **Rename** (`F2`), **Delete**, **Properties** (`Alt+Enter`).
- **More Windows options…** lists what Windows and your apps add to the right-click menu, such as Open with, Print, Scan with Microsoft Defender, or 7-Zip.

## Properties

Shows type, location, size (folders are counted), dates, and flags (read-only, hidden, compressed, encrypted). It also shows:

- whether a file is **online-only in OneDrive** (opening it downloads it);
- whether Adukku treats it as **protected** (system and program files).

**Windows Properties…** opens the full Windows window, with security and previous versions.

## OneDrive

Files that are only in the cloud have a cloud mark; files set to "Always keep on this device" have a green mark. Previews are never made for online-only files, so browsing doesn't download them.

## Win+E (optional)

**Settings → Open Adukku with Win+E** makes the Win+E shortcut open Adukku's Files instead of File Explorer.

- It only affects your Windows account, and turning it off brings File Explorer back.
- Folders that other apps open still open in File Explorer.
- It isn't available in the Microsoft Store version, because Store apps can't change this setting.

## What Files doesn't do yet

- It can't browse phones connected by USB (MTP) or "This PC" special folders such as Control Panel.
- On a very large folder (tens of thousands of items), the first view can take a moment; Adukku then shows the items in pages of 400 as you scroll.
- The names in "More Windows options" come from Windows. On a non-English Windows, a few actions that Adukku already offers itself may show up twice.
- It has been tested in a browser and by the automatic Windows build, but not yet by a person on a real PC.
