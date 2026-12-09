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

**What's filling your Windows drive** (top of the first step) shows how full C
is and how big Downloads, Videos, Pictures and the others are, with links to
Startup apps and Junk. Those two often make a PC slow too.

**Keep new files off C too** (bottom of the first step) moves Windows' own
Documents, Downloads, Pictures, Videos and Music folders to your files drive,
like File Explorer's *Properties → Location → Move*:

- They keep their names everywhere: in File Explorer, Save dialogs and every
  app. They just live on E (as `E:\My Files\Documents`, `...\Downloads`,
  `...\Photos`...), so new downloads stop filling C.
- Everything inside moves too, checked byte for byte. A name already taken on
  E gets " (2)"; nothing is mixed or replaced.
- Only when everything moved does Windows get the new place. If a file is in
  use (Outlook's mail file, an open Word document), the place stays the same.
  The app tells you what to close, and you try again or Undo.
- Folders kept by OneDrive are left to OneDrive's own settings.
- Undo tells Windows the old place again and moves everything back.
- Restart open apps (or the PC) afterwards so they notice.

## 2. Choose what to organise

**How deep should it look?**

- **My folders**: Documents, Downloads, Pictures, Videos and Music (as ticked).
- **Deep check: every drive**: also every folder at the top of each drive that
  has a job (C included). Left alone: Windows, Program Files, Users,
  ProgramData, drivers and recovery folders; anything with an installed
  program or game inside; folders with programs or scripts in them (tools like
  `C:\ffmpeg`, which other software finds by its place) or listed in Windows'
  PATH; projects; and the "My Files" folders already organised.
- **Custom**: your folders plus folders you pick.

**Each folder is looked at as a whole**, and goes where it belongs (its
inside stays exactly as it was):

| Recognised as | How | Goes to |
|---|---|---|
| Game installer | a setup.exe with .bin parts, an .iso, `_Redist`; GOG `setup_..._(12345).exe`; repack names | `My Files\Game installers` on the **games** drive |
| Movie | mostly video, film-style name: `Name (2014)`, `Name.2014.1080p`, BluRay, WEBRip… | `Movies` |
| TV show | `S01E02`, `1x02`, `Season 2` | `TV Shows` |
| Course | numbered lessons, or "course", "tutorial", "Udemy" in the name | `Courses` |
| Photo album | mostly photos | `Photos\Albums` |
| Music album | mostly music | `Music` |
| Documents | mostly documents | `Documents` |
| Anything else | mixed | next to its library (`Documents`, `Downloads`…) |

A folder that is only a category (`C:\Movies`, `Downloads\TV Shows`,
`New folder`) is opened up, and what's inside is filed one by one, so you never
get `Movies\Movies`. Loose files are recognised too: `Breaking.Bad.S02E03.mkv`
goes to `TV Shows\Breaking Bad`, a film file (200 MB or more, film-style name) to
`Movies`, a GOG or repack installer to `Game installers`. Phone clips
(`VID_2024...`) and holiday folders ("Goa 2023") stay videos and albums, not films.

**Private folders.** Folders you add here move, whole and unchanged, into
`My Files\Private` on the files drive. No rule ever touches them (not even
"send to the Recycle Bin"). Adukku never indexes them for search, never makes
picture previews of them, never suggests them in Make room, and gives the
Private folder the Windows "hidden" mark. Hidden is not locked: anyone who
shows hidden items can open it. For real protection use the encrypted backup
or BitLocker. Adukku doesn't try to guess what is private by looking at your
pictures.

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
- Recognising movies, shows, courses and game installers works from names and
  what a folder holds, not by watching videos. Odd names can land in the
  wrong place; the preview shows every destination, so untick anything wrong.
- A game you downloaded but never installed is only recognised when it looks
  like an installer (setup + parts, .iso, GOG/repack names).
- Dates: photo dates come from the camera when present; videos use a date in
  the name or the file date.
