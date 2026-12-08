# Organise my PC

Give each drive a job, say how you like things arranged, look at every change,
then let the app do it. Everything it moves can be put back with **Undo**.

## 1. Give each drive a job

| Job | What it means |
|---|---|
| Keep lean | Windows and programs. Your personal files move off it (if another drive is set for "My files"). |
| My files | Documents, photos, videos and everything else you organise go here, into one main folder (default `My Files`). |
| Photos, videos and music | Optional: if set, media goes here and other files go to the "My files" drive. |
| Games | Where games should live. See "Games" below. |
| Don't use | Never read from or written to. USB sticks and network drives start like this. |

The app suggests jobs: the Windows drive keeps lean; with two or more other
drives, the one that already has games (or the biggest) is for games and the
next is for your files. Change any of them.

## 2. Choose what to organise

Your library folders: Documents, Downloads, Pictures, Videos and Music are on
by default; Desktop is off (many people like their Desktop as it is). Ground
rules you can switch:

- **Move my files off the system drive** (off = tidy into folders on the same drive).
- **Keep my existing folders together**: a folder like `Documents\College`
  moves as one piece, unchanged inside (recommended). Off = its files are
  sorted too.
- **Use the date a photo was taken** (from the camera). Otherwise a date in
  the file name (`Screenshot 2025-02-01`, WhatsApp `IMG-20240312-WA0001`,
  `IMG_20230101`) is used, then the file date.
- **Also organise unknown file types** (off by default: they stay put).
- **Remove folders that end up empty** (only ones this run emptied).
- **Send installers older than a month to the Recycle Bin**.
- **Don't touch files changed in the last N days** (default 7).

## 3. Choose how things are arranged

Pick a **style** (Tidy, Photo lover, Everything by year, Just tidy without
moving drives, Organise and clear out), then fine-tune each kind:

| Kind | Choices (example) |
|---|---|
| Photos | by year and month (`Photos\2024\03 March`), by year, all together |
| Screenshots | by year, all together |
| Videos | by year, by year and month, all together |
| Documents | by what they are (`Documents\Tax`, using Smart Collections), by type (`PDFs`, `Word`...), by year, all together |
| Music, archives, installers, e-books, other | all together or by year |

**Rules** are checked top to bottom; the first that fits wins. Add any of the
one-click ideas (leave my Desktop alone, don't move PDFs, don't touch the last
30 days, recycle old installers/screenshots/zips/downloads, recycle ALL images
(asks twice), big videos to the media drive, keep Work papers in place, tax
papers in `Tax\{year}`, leave my music alone...), or **make your own**: when
(kind, folder, name contains, older than, bigger than, file endings) → then
(leave it, move it to a drive or a folder like `Tax/{year}`, or Recycle Bin).
A rule that would send every matching file to the Recycle Bin is shown in red
and asks for confirmation.

## 4. Preview, then organise

The preview shows how many items move, how many go to the Recycle Bin and how
many stay (with the reasons), how much free space each drive will have
afterwards, every single change (untick any to leave it), what is left alone on
purpose, and the games advice. Nothing happens until you press
**Organise now** and confirm.

## Safety

- **Never touched:** Windows, program folders, AppData, hidden and system
  files; folders that belong to apps or games (Outlook files, `My Games`,
  Visual Studio, Zoom, WhatsApp...); software projects (`.git`,
  `package.json`...); folders holding programs (`.exe` with `.dll`); links and
  junctions; shortcuts, settings files, mail stores, half-downloaded files,
  Office lock files and secret files (`.env`, keys); OneDrive online-only files
  (moving one would download it); anything changed in the last 7 days.
- **Moves never overwrite.** A name already taken becomes `name (2).ext`.
- **Between drives, every file is copied, checked byte for byte (size and a
  BLAKE2 fingerprint), and only then is the original removed.** If the
  original is in use, both copies are kept and you're told.
- **A file that changed after the preview is skipped.**
- **Space:** a drive always keeps at least 5% (and at least 2 GB) free; files
  that wouldn't fit stay where they are.
- **Recycle Bin only** for anything removed (as everywhere in the app).
- **Every step is written to a journal before it happens**, so a crash or power
  cut never loses track. **Undo** moves everything back that is still where the
  run put it, and recreates the folders it removed.

## Games

Installed games are **never moved file by file**: Steam, Epic, Xbox and the
others keep records of where each game is, and a raw move breaks them. The
preview lists every game that isn't on the games drive, with the exact steps
for its launcher (for example, *Steam: Settings > Storage > add a library on D:,
then Move*). Games not played for 6 months are listed with how much space they
use and a link to the Uninstaller.

## Limits

- Apps that remember recent files (Word's recent list, shortcuts) will not find
  moved files at their old place.
- The app does not change where Windows thinks your Documents or Pictures
  folder is (Properties > Location). That is a possible later option.
- Dates: photo dates come from the camera when present; videos use a date in
  the name or the file date.
