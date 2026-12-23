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

## First results (23 December 2026)

Measured on a GitHub build machine: AMD EPYC 7763 with 4 threads, 16 GB memory,
Windows Server 2025, **no graphics card, antivirus scanning off**, the 100,000
files on a separate virtual disk. It is not a laptop, so read these as "which is
faster and roughly by how much", not as what a real PC will show.

Middle value of the rounds, from the key press to rows on the screen:

| App | First rows | Final sorted list | Rounds |
| --- | --- | --- | --- |
| This test app, opened again | 0.09 s | 0.18 s | 5 |
| File Explorer, opened again | 0.52 s | 2.5 s | 5 |
| Adukku (main, 22 Dec), opened again | 4.7 s | 4.7 s | 5 |
| This test app, first open | 0.07 s | 0.27 s | 5 |
| File Explorer, first open | 0.36 s | 2.6 s | 4 |
| Adukku, first open | 6.5 s | 6.5 s | 3 |

The same outside observer (`ci/watch.cpp`) timed all of these from the screen,
to within about 0.03 s, except Adukku's first open, which was timed inside its
own page. "First open" means the disk had just been detached and attached, which
empties what Windows remembers about the folder. In two earlier runs Adukku took
5.7 to 10.2 s.

- **Where Adukku's time goes:** reading and sorting the folder takes about 0.9 s
  and turning it into JSON about 0.2 s, but the whole request takes about 5 s. The
  other 4 s is probably the web server layer converting 100,000 entries before it
  sends them. That was worked out by subtraction, not measured directly.
- **Reaching the end:** Adukku adds 400 rows at a time. After 20 seconds of
  scrolling straight down it had reached row 24,000 of 100,000.
- **Scrolling smoothness: not settled.** With no graphics card or real screen,
  this test app missed 6 to 15% of frames (longest gap 47 ms), and Adukku's page
  4 to 5% (longest gap 94 ms). The two are counted differently, so neither is
  shown to be smoother. Drawing one frame of this app took about 2 ms.
- **What this app leaves out:** it does less work than either of the others, so a
  finished native file manager would be slower than these figures.
