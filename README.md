# Adukku

*Adukku* (Malayalam: "arrange neatly") is the app's name from version 3.1 on. It was called WindowsStorageSense; the code repository keeps that name, and your data stays in the same folder.

A modern Windows desktop utility that brings **WinDirStat + Revo Uninstaller + TreeSize + System Monitor** into a single, beautiful application — shipped as a proper NSIS installer like any market-grade software.

---

## Architecture

| Layer     | Technology |
|-----------|------------|
| Frontend  | Electron 45 + React 18 + Tailwind CSS + Recharts |
| Backend   | Python 3.11 FastAPI (local HTTP on `127.0.0.1:8765`) |
| Database  | SQLite (all data stays on-device, never leaves the machine) |
| Packaging | PyInstaller → one-directory bundle; electron-builder → NSIS installer |

### How the EXE works

```
Adukku-Setup-<version>.exe      (NSIS installer)
 └─ installs →  Adukku/
       ├─ Adukku.exe                   (Electron shell)
       └─ resources/
             ├─ app.asar               (React UI)
             └─ backend/              (PyInstaller bundle)
                   ├─ main.exe         (FastAPI + uvicorn)
                   └─ *.dll / *.pyd   (all Python C-extensions bundled)
```

On launch Electron generates a random per-launch API token, starts `resources/backend/main.exe` with it, waits for that backend to answer on `/health` (and to prove it holds the token), then shows the main window. No Python installation required on the end-user's machine.

---

## Features

| # | Feature | Description |
|---|---------|-------------|
| 1 | **Dashboard** | Drive usage, storage breakdown pie chart, health score ring, quick wins |
| 2 | **Deep Analyzer** | Largest files, extension stats, age distribution, orphaned files, folder tree |
| 3 | **System Monitor** | Live CPU/RAM/disk I/O/network gauges + sparklines updated every 2 s |
| 4 | **Files** | A full file browser: tabs, back/forward, sortable columns, picture previews, Shift/Ctrl selection and arrow keys, drag and drop (also to and from File Explorer and other apps), copy and move with progress, pause and cancel, a Replace / Skip / Keep both choice, Undo (Ctrl+Z), the Recycle Bin with Put back, Properties, OneDrive online-only markers, the shared Windows clipboard, "More Windows options" from the right-click menu, and optionally Win+E. See [docs/FILES.md](docs/FILES.md) |
| 5 | **Smart Optimizer** | Empty folder finder, similar folder merger, C-drive hog analysis, SSD/HDD placement |
| 6 | **Media Organizer** | Preview, then move photos/videos/music into your Pictures/Videos/Music libraries (never from system, program or app-data folders) |
| 7 | **Downloads Manager** | Sort the Downloads folder by type and recycle stale items, both with a preview first |
| 8 | **Junk Cleaner** | Temp files older than a day, thumbnail cache, Windows Update and Delivery Optimization caches, error reports, crash dumps, browser and package-manager caches, Recycle Bin |
| 9 | **Duplicate Finder** | Size + content-hash matching; re-verifies every file before removing it and always keeps one copy |
| 10 | **Quick Transfer** | LAN/WiFi file sharing behind a link with a random token, plus optional upload to file.io |
| 11 | **Startup Manager** | Enable/disable startup programs the same way Task Manager does, so changes show up in both |
| 12 | **Uninstaller** | Run an app's registered uninstaller, then review leftover folders (recycled on request) and registry keys (listed only) |
| 13 | **Games Library** | Detect Steam/Origin games, show sizes |
| 14 | **Drive Advisor** | SSD vs HDD placement recommendations |
| 15 | **One-Click Cleanup** | Shows what it would remove (junk + empty folders in your own folders), then cleans after you confirm |
| 16 | **HTML Report Export** | Self-contained analysis report opened in system browser |
| 17 | **Command Palette** | Ctrl+K fuzzy-search navigation across all pages |
| 18 | **Toast Notifications** | Success/error/warning/info slide-in toasts |
| 19 | **Error Boundary** | React crash boundary — shows "Try again" instead of white screen |
| 20 | **Tray Icon** | Runs in the system tray; minimize-to-tray instead of quit |
| 24 | **Organise my PC** | Give each drive a job (keep C lean, games on D, files on E), check your folders, every drive (deep check) or folders you pick, choose a style and rules (12 one-click ideas or your own), preview every change, then organise: photos by date taken, documents by what they are, folders kept together and recognised (movies, TV shows, courses, albums, game installers to the games drive), private folders kept out of sight, and Windows' Documents/Downloads moved off C the Windows way. Verified moves, journal, Undo. Games are moved with their own launcher, never file by file. See [docs/ORGANISE.md](docs/ORGANISE.md) |
| 23 | **Coming up** | Finds "valid till / renewal due / warranty ends" dates inside your documents, adds your own reminders (🔔 on any search result), and tells you once a day when something needs attention. The notification never names a file |
| 22 | **Home & Make room** | A start page: search box, where your space is, and one list of what you could clear (old installers, screenshots, big old videos, forgotten downloads, duplicates, junk), each file counted once, with the rule in plain words. Important files (tax, IDs, insurance...) are never suggested |
| 25 | **Automatic updates** | New versions download in the background from GitHub Releases and install on restart (or when you quit). Can be turned off in Settings |
| 21 | **Find by what's inside** | Search your files by their contents and meaning ("rent agreement my landlord sent last year"), in English, Hindi, Malayalam and more. PDFs, Office, emails, text; photos and scans with Windows OCR. Runs fully on this PC. Ctrl+Shift+F |

---

## Built-in file viewers

Open **Open File** in the sidebar, double-click a file in File Explorer,
drop a file onto the viewer, or use **Open with** in Windows. The app
supports audio and video (native playback or FFmpeg fallback), images
(including multi-page TIFF), searchable PDFs, text/JSON, and archives.
Archive extraction is a separate, explicit action, and existing files are
not overwritten. Unsupported file types can still be opened with another app.

## Find by what's inside

Open **Find** (Ctrl+Shift+F), check which folders to search, and choose
**Start indexing**. Then type what you remember about a file. The app
understands file types, dates, folders and sizes in your question, finds
exact words and similar meaning, and opens PDFs at the matching page.
Everything, including the small AI model, runs on your PC. How it works,
limits and privacy: [docs/CONTENT_SEARCH.md](docs/CONTENT_SEARCH.md).

## Building a Windows Installer (EXE)

Short version, and how to get it into the Microsoft Store: [docs/PUBLISHING.md](docs/PUBLISHING.md).

### Prerequisites (Windows)

- **Python 3.11+** — [python.org](https://www.python.org/downloads/)
- **Node.js 24** — [nodejs.org](https://nodejs.org/)
- **Git**

### One-command build

```powershell
# From the repository root on Windows:
.\scripts\build-win.ps1
```

This will:
1. Install Pillow and generate `frontend/public/icon.ico` + `tray-icon.png`;
   download the pinned FFmpeg, 7-Zip and search model (`scripts/fetch-tools.py`)
2. Run the backend test suite (skip with `-SkipTests`)
3. Install Python deps + PyInstaller; compile `backend/dist/main/main.exe`
4. Install npm deps; build the React app with Vite
5. Run electron-builder to produce `frontend/dist-electron/Adukku-Setup-3.1.0.exe`

### Manual steps

```powershell
# 1. Generate icons
pip install Pillow
python scripts/generate-icon.py

# 2. Compile Python backend
cd backend
pip install --require-hashes -r requirements-build.lock
pyinstaller backend.spec --clean --noconfirm
cd ..

# 3. Build React frontend
cd frontend
npm install
npm run build:react
cd ..

# 4. Package with electron-builder
cd frontend
npm run build:electron
```

### GitHub Actions (automated releases)

Push a version tag to trigger an automated build and GitHub Release:

```bash
git tag v3.1.0
git push origin v3.1.0
```

The workflow in `.github/workflows/build.yml` runs the backend tests on `windows-latest`, builds only if they pass, and attaches the `.exe` installer to the release automatically. It can also be started by hand from the Actions tab (`workflow_dispatch`).

---

## Development

Python packages are locked: `backend/requirements*.lock` list every package,
including the ones pulled in indirectly, with exact versions and checksums,
so two builds a week apart install the same thing. To change a version, edit
`requirements.txt` (or `requirements-build.txt` / `requirements-dev.txt`),
then regenerate the locks with
`uv pip compile <file>.txt -c constraints.txt --universal --python-version 3.11 --generate-hashes -o <file>.lock`
and run the tests. `constraints.txt` holds back packages that broke things
before.

```bash
# Install Python deps
pip install --require-hashes -r backend/requirements.lock

# Install npm deps
cd frontend && npm install && cd ..

# Run in dev mode (hot-reload React + live backend)
cd frontend && npm run dev
```

### Tests

```bash
cd backend
pip install --require-hashes -r requirements-dev.lock
python -m pytest -q
```

The suite covers every code path that deletes or moves files, plus the API's
authentication. It runs against a fake Windows folder layout in a temp
directory and a fake Recycle Bin, so it never touches real files and also
runs on Linux/macOS. Registry access is faked the same way.

Every delete endpoint accepts `dry_run: true`, which reports exactly what
would be removed (and why anything would be skipped) without touching the
disk. The UI uses it for its preview-then-confirm steps (One-Click Cleanup,
Downloads organize / stale clean-up).

---

## Troubleshooting

### `build-win.ps1` is "not recognized as a cmdlet, function, script file, or operable program"

This error means PowerShell could not load the script. Two common causes:

**1. Wrong working directory**

You must run the script from the **repository root**, not from inside a sub-folder and not from a drive root:

```powershell
# Clone the repo, then cd into it:
git clone https://github.com/prasadamal/WindowsStorageSense.git
cd WindowsStorageSense

# Now run the build script:
.\scripts\build-win.ps1
```

**2. PowerShell execution policy blocks scripts**

Fresh Windows installations default to the `Restricted` execution policy, which prevents running any `.ps1` file.  Run this once in an **elevated** (Administrator) PowerShell window to allow local scripts:

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

`RemoteSigned` lets you run local scripts (like this one) while still requiring downloaded scripts to be signed.  Re-run `.\scripts\build-win.ps1` after setting the policy.

**3. PowerShell version too old**

The build script requires **PowerShell 5.1 or later** (shipped with Windows 10/11).  Check your version with:

```powershell
$PSVersionTable.PSVersion
```

If you are on Windows 7/8 you may need to install [WMF 5.1](https://www.microsoft.com/en-us/download/details.aspx?id=54616).

---

## Security and safety

- **Local only.** The backend listens on `127.0.0.1:8765` and only accepts
  requests that carry the random token Electron generates at each launch, so
  other programs and web pages on the machine cannot drive it. Requests with a
  foreign `Host` header are rejected (no DNS rebinding) and the API docs are
  turned off.
- **Data.** Scan results are stored in SQLite at
  `%LOCALAPPDATA%\WindowsStorageSense\`; only the two most recent scans are
  kept. No telemetry.
- **Search index.** The "Find by what's inside" index stays on this PC
  (`content_index.db` next to the database), can be deleted any time from the
  Find page, and never includes protected folders or secret files (system
  and app folders, AppData, browser profiles, password vaults, keys, `.env`).
  The search model and OCR run locally; this feature only reads files, it
  never changes, moves or deletes them.
- **Network.** The app makes no outbound connections except two: the
  automatic update check, which downloads `latest.yml` (and, when there is a
  newer version, the installer, checked against its SHA-512) from this
  project's GitHub Releases and sends nothing about your files (turn it off in
  Settings → Updates); and *Quick Transfer → internet upload*, which sends the
  one file you picked to file.io. LAN sharing only serves the files you chose, and only to someone
  who has the link (it contains a random token); stop sharing to close it.
- **Copying and moving.** Nothing is overwritten in place: "Replace" first
  sends the old item to the Recycle Bin. Copies are written to a temporary
  file and renamed only when complete, so a stopped copy leaves no half files.
  A move between drives deletes the original only after the copy matches it
  byte for byte. Links and folder junctions are never followed.
- **Deleting.** Everything the app removes goes to the Recycle Bin (via
  `send2trash`), with two exceptions it tells you about first:
  *Empty Recycle Bin* in the Junk Cleaner is permanent, and items Windows
  could not put in the Recycle Bin (on removable/network drives, or larger
  than the bin) are skipped instead of being deleted.
  Note that junk moved to the Recycle Bin only frees space once the bin is
  emptied.
- **Protected locations.** `C:\Windows`, `Program Files`, the app's own data
  folder and drive-root system folders are never modified. User-profile and
  AppData folders themselves can't be removed, and tidy-up features (empty
  folders, media organizer) never reach into AppData, ProgramData, hidden
  folders or package folders such as `node_modules`.
- **Organise my PC.** Shows every change before doing anything. Moves never
  overwrite; between drives each file is copied, verified byte for byte and
  only then removed from its old place; every step is journaled and can be
  undone. App, game, project and system folders are never moved.
- **Uninstaller.** The uninstall command is always read from the registry by
  the backend; the UI cannot supply a command to run.
