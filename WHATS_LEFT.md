# What's left

## Release status

The draft PR adds built-in audio/video, image, PDF, archive and text viewers,
with File Explorer, drag-and-drop and Windows Open With integration. The
current polish pass adds media keys, frame capture and step controls, an image
filmstrip and slideshow, PDF outline and resume, and a CSV/TSV table preview.
Windows CI runs backend tests before building; a new smoke step installs the
actual NSIS artifact and checks that it starts with its bundled backend.

**Not yet a public release:** advanced format and workflow tests on Windows;
final name and app license; signing and SmartScreen; update strategy and
winget. Recycle Bin and dry-run safeguards remain on.
CI now also builds a preview Microsoft Store package (.appx); the steps to
publish are in [docs/PUBLISHING.md](docs/PUBLISHING.md).
Files is now a full file browser (tabs, copy queue, Undo, Recycle Bin, Windows
clipboard, More Windows options, optional Win+E), the sidebar has six areas,
and the app updates itself from GitHub Releases. Not yet tried by a person on
a real PC: Windows clipboard sharing, More Windows options, Windows
Properties, Win+E, real drag into other apps, and a real update from one
release to the next (needs two tagged releases).
Organise my PC can now check whole drives (deep check) or chosen folders,
recognises movies, TV shows, courses, albums and game installers, keeps
private folders out of sight, and can move Windows' Documents/Downloads/
Pictures/Videos/Music folders to the files drive. Changing those Windows
folder locations (SHSetKnownFolderPath) has only been tested with a stand-in,
not on a real Windows PC yet.
Release report fixes (9 Dec): cross-drive folder moves never half-delete an
original (read-only files cleared, files in use reported, Undo merges back);
interrupted runs and copies are repaired on the next start (without holding
up the start when a drive is stuck) and quitting during a move asks first,
then stops after the file it is at; "Organize Downloads" previews, skips downloads in
progress and recent files, and has Undo; Python packages are locked with
hashes; opening files from the window refuses programs; Internet Transfer
says plainly that files go to file.io; a privacy policy draft is in
docs/PRIVACY_POLICY.md. Moving Windows' Downloads folder is now exercised for
real on GitHub's disposable Windows machines. Still needs a person on a real
PC: the quit prompt, and a power cut in the middle of a move.

## Find by what's inside (branch `claude/content-search`, built on PR #17)

Private search of files by contents and meaning; details in
[docs/CONTENT_SEARCH.md](docs/CONTENT_SEARCH.md).

**Done:** backend package `backend/content_search/` (safe folder rules,
extractors for PDF/Office/HTML/EML/RTF/text, optional Windows OCR, FTS5 word
index, multilingual meaning model, query understanding, hybrid ranking,
pausable low-priority background indexer, `/search/*` API); Find page
(Ctrl+Shift+F) with chips, snippets, keyboard use and index panel; PDFs open
at the matching page; File Explorer name search uses the index when it can;
model bundled at build time (pinned SHA-256); `main.exe --self-check` run by
the Windows smoke test; 128 new backend tests (272 in all), plus 6 new frontend tests.

**Confirmed on Windows CI (run 47977939460, 8 Dec 2026):** all 272 backend
tests pass on Windows (real model included); the installer builds; after a
silent install the bundled backend's self-check passes: FTS5 keeps Hindi and
Malayalam words whole (SQLite 3.45.1), PDF text is read, the model loads from
`resources\models`, and Windows OCR works in the frozen app (read "Password
2024" from a test image; the runner only has English OCR). Installer grew
from 240 MB to 337 MB (+98 MB).

**Still needs a real Windows PC:**
- OCR on real photos and scans, and which OCR languages the PC has
  (probably not Hindi/Malayalam script).
- Indexing speed and how quiet it feels on a typical laptop (HDD vs SSD,
  4-core CPU), and battery-saver auto-pause.
- OneDrive "files on demand": online-only files are listed by name but not
  opened (opening one would download it). Check on a PC with OneDrive.
- A real 5-10k document library: result quality for Amal's own Malayalam
  and Hindi documents.

**Added after Forward review (9 Dec):** Smart Collections (documents sorted
into 14 everyday groups without moving files; sensitive-number kinds noted),
and "Where did my files come from?" on the Downloads page. The rest of the plan,
in order: expiry/renewal reminders and a "Coming up" list; encrypted backup of
collections; "Send to" and tray drop; a Vault with Windows Hello (needs a
security review); weekly digest.

**Home and Make room (10 Dec):** new Home page and a shared clean-up plan
(`backend/cleanup_plan.py`, `home_api.py`). See docs/CONTENT_SEARCH.md. Still to
do: thumbnails need a real PC check; "Unused apps" and "Old downloads by source"
rules; wire the Health page's score to the same plan; per-rule "keep this
forever" (never suggest again).

**Coming up (11 Dec):** expiry/renewal dates found inside documents, your own
reminders, a Coming up page and Home section, and a private daily notification.
Needs a real PC: the Windows notification itself (appears from the tray?) and
how often a wrong "expires" match shows up in real documents. Still to do: a
Windows scheduled task so reminders can fire when the app is closed; snooze.

**Organise my PC (12 Dec):** drive jobs, styles, layouts, switches, 12 rule
ideas + custom rules, preview, verified moves, journal and Undo. See
docs/ORGANISE.md. Needs a real PC: moving between real drives (speed, files in
use), OneDrive folders, how the suggested drive jobs look on real machines.
Later: change Windows' own Documents/Pictures location (Properties > Location);
a "watch my Downloads" mode that files new downloads automatically; moving
Steam libraries through Steam itself.

**Next steps for this feature:** live file
watcher (ReadDirectoryChangesW) instead of the 6-hour re-check; `sqlite-vec`
for very large libraries; old .doc/.xls/.ppt text; "search inside this
folder" from File Explorer.

**Decisions for Amal:**
1. *Model size:* bundling adds about 100 MB to the installer. Alternative:
   download once on first use (needs an internet connection once, after the
   user agrees). Recommended: keep it bundled; "no outbound connections" is a
   selling point.
2. *OCR default:* currently **off** (slow; most value is in PDFs and Office
   files). Recommended: off, with the toggle shown on the Find page.
3. *Name:* still open; "Find by what's inside" is a feature name, not an app
   name.

## What would make it stand out

In order, after a verified installer:

1. **A space recovery plan, not just a size chart.** Snapshot scans, compare
   growth over time and show where space went. Group cleanup suggestions by
   recoverability. Show the exact files and the space reclaimed now versus
   space still in the Recycle Bin.
2. **Find and act without waiting on a full rescan.** Build an opt-in local
   index with fast incremental updates. Design for multiple drives, offline
   drives and interrupted scans; support cancel/resume and measured progress.
3. **One workspace for triage.** Quick-preview files in the file list, keep
   folder navigation and search in sync, and offer previewable bulk actions
   with a recoverable history.
4. **Refine and extend the viewers.** Cover PDF thumbnails, media subtitle
   timing and volume boost, rendered Markdown, Office/EPUB and comics.
   Use generated fixture files and verify the promised format matrix on
   Windows rather than claiming support from file extensions alone.

## Original scope and history

The notes below are the historical baseline, not current status.

Status as of 4 December 2026, branch `claude/clever-archimedes-rhafm3` (not merged).

Goal: a release that stands out. That means the storage tools *plus* built-in
viewers that open almost any file: a video/audio player for every format
(MKV, AVI, HEVC, AC-3/DTS...), an image viewer (HEIC, RAW, PSD, TIFF...), a
PDF viewer and an archive manager (ZIP, RAR, 7z, TAR, ISO...).

## Where we stand

### Done and pushed (round 1: make the existing app safe)
- CI fixed; backend tests run on Windows before every build.
- Every delete/move goes through one safe helper: Recycle Bin only, dry-run,
  protected folders, refuses items Windows would delete permanently.
- Fixed data-loss bugs (duplicates, uninstaller leftovers, empty folders,
  folder merge, media organizer).
- Local API locked down (per-launch token, host check, no shell commands from
  the UI, XSS fixes).
- Startup Manager uses Task Manager's mechanism; scheduler fixed.
- `smartnotes/` removed; dependencies updated (Python 3.11+); README accurate.

### Done in this round: the backend for the viewers (tested, UI still missing)
- **Bundled tools**: `scripts/fetch-tools.py` downloads FFmpeg 9.1 and
  7-Zip 26.06, pinned by SHA-256. CI, `build-win.ps1` and the installer
  (`resources/tools`) are wired. Licenses are in `THIRD_PARTY_NOTICES.md`.
- **Media engine** (`backend/media_engine.py`):
  - probes any file;
  - plays it **direct**, **remux** (copies the video, converts only the audio,
    almost no CPU) or **transcode** (H.264, uses NVIDIA/Intel/AMD GPU
    encoders when present);
  - exact keyframe seeking;
  - HDR to SDR tone mapping;
  - embedded + external subtitles converted to WebVTT, with encoding detection;
  - burn-in for picture subtitles (PGS/VobSub) and styled ASS;
  - seek-bar thumbnails, cover art, chapters, audio-track choice.
- **Image engine** (`backend/image_engine.py`):
  - HEIC/HEIF, TIFF (multi-page, 16-bit), PSD, TGA, DDS, JPEG 2000, camera
    RAW (via embedded preview or LibRaw), and more;
  - EXIF rotation, EXIF/GPS info, cached thumbnails.
- **Archive engine** (`backend/archive_engine.py`):
  - list / extract all or selected / test / create (zip with AES-256, 7z with
    encrypted names, tar);
  - background jobs with progress and cancel; password detection;
  - never overwrites (renames instead); keeps Windows' "downloaded from the
    internet" mark;
  - checked against zip-slip (`../` and absolute paths stay inside the
    target folder).
- **API**: `/view/*` (player, images, text, siblings playlist, print,
  wallpaper, reveal) and `/archive/*`.
  - Media elements load files through **signed URLs**, which are valid for one
    file only and expire.
  - Token auth is now a pure ASGI middleware, so streams stop when the player
    disconnects.
- **Tests**: 141 pass. That includes 13 new tests for the player engine, run
  against real FFmpeg on generated MKV/AVI/HEVC/FLAC/WMA samples.
- **Packaging**: verified here with a Linux PyInstaller build. The frozen
  backend reports FFmpeg, 7-Zip, HEIC, RAW, HDR tone mapping and styled
  subtitles all available.

## What's left

### 1. The viewer UI: the user-visible half (largest item)
- **Universal `/view` page** that picks the viewer by file type; "Open file"
  page with drag & drop and recent files.
- **Video/audio player.** Custom controls:
  - seek bar with hover thumbnails and chapter marks;
  - audio-track and subtitle menus (embedded, external, load file, burn-in);
  - subtitle size, position and delay;
  - speed 0.25-4x, volume boost, A-B loop, frame step, screenshot;
  - picture-in-picture, fullscreen, keyboard shortcuts;
  - resume position, folder playlist with auto-next;
  - Windows media keys (Media Session API).

  Playback logic: direct → remux → transcode fallback, chosen with
  `canPlayType`. In streamed modes, displayed time = offset + element time.
- **Image viewer**:
  - zoom at the cursor, pan, fit / 1:1, rotate, fullscreen;
  - next/previous in the folder, filmstrip, slideshow;
  - EXIF panel, delete to Recycle Bin, set as wallpaper, copy.
- **PDF viewer** (`pdfjs-dist`):
  - continuous scroll, zoom, search, thumbnails, outline;
  - password prompt, dark mode, remember last page, print through Windows.
- **Archive manager**:
  - browse inside the archive, extract all/selected with progress;
  - "Add to archive" dialog, password prompt, preview a file inside an
    archive.
- **Text/code viewer**: highlight.js, Markdown (marked + DOMPurify), JSON
  pretty-print, CSV table.
- **File Explorer integration**: double-click opens in the built-in viewer;
  context menu gets "Extract here / to folder" and "Add to archive".

### 2. Electron
- Upgrade Electron 30 (end of life) to 45 and electron-builder 24 to 26.
- After the upgrade, drag & drop needs `webUtils.getPathForFile` (`File.path`
  was removed).
- Single-instance lock; open a file passed on the command line or from a
  second launch.
- `fileAssociations` so the app appears in Windows "Open with" for video,
  audio, image, PDF and archive types.
- Check that pdf.js workers load from the packaged `file://` app. If not,
  serve the UI from a custom `app://` protocol and add it to the backend's
  CORS list.

### 3. Tests still to write as files
- Image engine and archive engine: the smoke tests passed by hand; turn them
  into pytest files:
  - HEIC/TIFF/EXIF;
  - 7z/zip with a password, wrong password, rename-on-conflict, zip-slip,
    tar symlink escape, damaged archive, cancel, protected destination.
- Viewer API: signed-URL rules, Range/206, stream returns MP4, `/view/text`
  encodings. Checked by hand; not yet in `tests/`.
- End to end: run the built UI in real Electron under a virtual display and
  play an MKV, show a HEIC, open a PDF, extract a RAR.

### 4. Only verifiable on Windows (CI or a real PC)
- The Windows FFmpeg/7-Zip builds themselves, GPU encoders (NVENC / Quick
  Sync / AMF), HEVC hardware decoding in Electron.
- PyInstaller packaging of pillow-heif/rawpy DLLs, the installer size
  (FFmpeg adds roughly 70 MB compressed), print/wallpaper/reveal.
- Registry, Startup Manager and Recycle Bin code from round 1.
- Nothing has run on Windows yet: CI only runs on `main`, pull requests and
  tags. Start it from the Actions tab (`workflow_dispatch`) on this branch.

### 5. Decisions

Made for you:
- **No cut to 5 features.** You asked for more, so the app becomes "storage
  + every viewer".
- **Bundle FFmpeg (GPL) and 7-Zip (LGPL + unRAR)** rather than ask users to
  install them.

Still open:
- **License**: there is no `LICENSE` file yet. Bundling GPL FFmpeg is fine for
  an open-source release (recommended: MIT or GPL-3.0), but pick one before
  publishing.
- **Name**: "Windows" is Microsoft's trademark and "Storage Sense" is a
  Windows feature. Needs a new name plus a trademark/domain/winget-ID check.
- **Junk cleaning**: caches currently go to the Recycle Bin, so no space is
  freed until it is emptied. Recommended: delete regenerable caches
  permanently, as every other cleaner does.
- **Code signing** (otherwise SmartScreen warns), auto-update, winget
  listing, first tagged release.
- **Not supported yet**: JPEG XL images, Office documents (DOCX/XLSX/PPTX),
  EPUB, and comic archives as a book view.
