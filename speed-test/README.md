# File list speed test

A small native Windows app (C++, Win32, Direct2D; no Electron, web view or
Python) that opens a folder of 100,000 files, scrolls it and times both. It
exists to answer one question before any rewrite: how much faster would a native
file list be on a given PC? It is a test, not a file manager.

- **One rule:** the window never waits for the disk. A reader thread lists the
  folder; the window thread only draws the rows on screen.
- **Test files:** made in a new folder of the app's own,
  `%LOCALAPPDATA%\FileListSpeedTest`. Existing files are never opened, changed or
  overwritten. *Remove test files* deletes only the names the app made; if
  anything else is in the folder, it stays.
- **Other folders:** *Open another folder* only reads names, sizes and dates.
- **Nothing leaves the PC.** *Copy results* puts text on the clipboard, without
  user or folder names.

## What the numbers mean

| Result | Meaning |
| --- | --- |
| First rows | From the start of opening until the first frame with rows was handed to Windows. The screen shows it up to one refresh later. |
| Full list | The same, until all rows were read, sorted ("file 2" before "file 10") and drawn. |
| Busy | The longest single stretch the window could not have answered a click. |
| Fast scrolling | 6 seconds at 10,000 pixels a second. |
| Frames missed | Screen refreshes that passed without a new frame. |

*First open* is only a true first open right after a restart. Later opens come
from Windows' memory. The app reads and shows less than File Explorer does: no
thumbnails, previews, real file icons, cloud status or other programs' add-ons.

## Build

Run `build.cmd` with Visual Studio's C++ tools installed. The *File list speed
test* workflow builds it too, then times it beside the installed Adukku and File
Explorer (`ci/`).
