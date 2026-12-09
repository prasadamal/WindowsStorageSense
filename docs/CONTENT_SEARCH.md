# Find by what's inside

Private search of your files by what they contain and what they mean, run
entirely on your PC. Type "rent agreement my landlord sent last year", "the
PDF with my PAN number" or "photo of the Wi-Fi password sticker" and get the
file, opened at the right page.

## Is there a gap? (checked December 2026)

| Tool | Finds text inside files? | Finds by meaning? | Reads photos/scans? | Notes |
|---|---|---|---|---|
| Windows Search (classic) | Yes, for indexed folders | No | No | Exact words only; indexing is often patchy. |
| Windows semantic search | Yes | Yes | Yes (images) | **Only on Copilot+ PCs** (needs an NPU of 40+ TOPS). Reviewers report it indexing only part of their files. |
| Everything (voidtools) | Slowly, with `content:` | No | No | Brilliant for file names; content search reads files at query time. |
| DocFetcher | Yes | No | No | Java app, keyword search only. |
| Copernic Desktop Search | Yes | No | No | Paid for most features; keyword search. |
| Small open-source projects (Kensaku, Ferret, magpie...) | Yes | Yes | Some, via Tesseract | Hobby projects, few users; separate tools to install. |

The gap is real: meaning search is either locked to new Copilot+ hardware or
lives in small separate tools. Most PCs in India are not Copilot+ PCs. None of
the mainstream options handle Hindi or Malayalam by meaning.

**Our angle:** built into an app people already use for their storage, works
on any Windows 10/11 PC, understands English, Hindi, Malayalam and ~90 other
languages (a question in one language can find a document in another), reads
photos and scans with Windows' own OCR (nothing extra to install), and never
connects to the internet.

Sources: [Microsoft: improved Windows Search on Copilot+ PCs](https://blogs.windows.com/windows-insider/2025/01/17/previewing-improved-windows-search-on-copilot-pcs-with-windows-insiders-in-the-dev-channel),
[Windows Central: semantic indexing](https://www.windowscentral.com/software-apps/windows-11/how-to-get-started-with-semantic-indexing-on-windows-11),
[Beebom: you probably can't use it](https://beebom.com/windows-11-semantic-search-rolling-out),
[TechRadar review](https://www.techradar.com/computing/windows/hate-windows-11s-search-microsoft-is-fixing-it-with-ai-and-that-almost-makes-me-want-to-buy-a-copilot-pc),
[Kensaku on AlternativeTo](https://alternativeto.net/software/kensaku/about/),
[Ferret](https://github.com/Atattia/ferret), [magpie](https://github.com/newdee/magpie/wiki).

## How to use it

1. Open **Find** in the sidebar (or press **Ctrl+Shift+F**).
2. Check the folders on the right. By default: Documents, Desktop, Downloads
   and Pictures (also when Windows keeps them on OneDrive). Add or remove any.
3. Choose **Start indexing**. The app reads your documents once, quietly in
   the background. After that it only re-reads files that changed (every 6
   hours, or when you choose **Update index**).
4. Type what you remember. The app shows what it understood as chips
   ("PDFs", "Last year (2025)", "In Downloads"). Click × on a chip to drop it.
5. Use ↑/↓ and Enter to open a result. PDFs open at the matching page. Other
   buttons: show in File Explorer, copy the path.

## How it works (plain words)

1. **Walk** the chosen folders, skipping anything that must never be read
   (see Privacy below).
2. **Read** each file's text: PDFs page by page, Word, Excel (each sheet),
   PowerPoint (each slide and its notes), OpenDocument, web pages, saved
   emails (.eml), RTF, and plain text, Markdown, CSV and code in any common
   encoding. Photos and scanned PDFs are read with Windows' own text
   recognition (OCR) if you turn it on.
3. **Cut** the text into passages of roughly a paragraph or two (300-500
   "tokens"), remembering the page, sheet or slide.
4. **Index** the passages two ways, in one database file:
   - a **word index** (SQLite FTS5 with BM25 ranking) for exact words, with
     Hindi/Malayalam words kept whole;
   - a **meaning index**: each passage becomes a list of 384 numbers from a
     small AI model (multilingual-e5-small). Passages about the same thing get
     similar numbers even if the words differ.
5. **Search**: your question is split into filters (type, date, folder,
   size) and words. The word index, the meaning index and file names each
   give a ranked list; these are merged with *reciprocal-rank fusion* (a file
   high in several lists wins), plus a small bonus for recent files and file
   names that match. Each result says why it matched: words, meaning, or name.

Only changed files are re-read: a file is skipped if its size and date are
unchanged, and if only the date changed its content fingerprint (hash) is
compared before re-reading. Deleted files disappear from the index on the
next run (and are hidden from results immediately).

## What it understands in a question

- **Types**: pdf, photo/picture/image/screenshot, excel/sheet/csv,
  word/docx, slides/powerpoint/deck, video/movie, song/music/audio,
  email, zip/archive (also फोटो, ഫോട്ടോ, वीडियो, വീഡിയോ).
- **Dates** (by the file's last-changed date): today, yesterday, this/last
  week, this/last month, this/last year, last 10 days, recent, "in March",
  "March 2024", "2024".
- **Folders**: "in Downloads", "from my Desktop folder", or the name of any
  folder you added.
- **Size**: big/large (over 25 MB), huge (over 500 MB), "over 5 MB", "under
  100 KB".
- **Common other wordings** (e.g. payslip ↔ salary slip, rent agreement ↔
  lease, CV ↔ resume, Aadhaar ↔ Aadhar) are searched too.

## Smart Collections (files sorted without moving them)

After reading a file, the app files it into everyday groups: Bills &
Receipts, Tax, IDs & Certificates, Money & Bank, Insurance, Travel, Medical,
Education, Work & Career, Home & Property, Warranty & Manuals, Vehicle, Legal
& Government, Screenshots & Photos. A file can be in up to three groups. The
rules are plain word lists and ID formats (GSTIN, IFSC, PNR...) in
`backend/content_search/collections.py`: nothing is sent anywhere and no model
is used. **Files are never moved or renamed**; a collection is just a saved
view. On the Find page, click a collection to list its files (and search inside
it).

The app also notices *kinds* of sensitive numbers (PAN; Aadhaar, checked with
its built-in check digit; payment cards, checked with the Luhn test) and shows
a gentle note. **Only the kind is stored, never the number.** This is the first
step towards a private Vault (see WHATS_LEFT.md).

## Where did this file come from? (Windows)

When a browser or chat app saves a file, Windows attaches a hidden note
(`Zone.Identifier`) with the download page. The **Downloads** page can group
your files by that source (WhatsApp, Gmail, IRCTC, your bank, GitHub...). It
only reads the note; it never changes it or the file. Files made on the PC or
copied from a USB drive have no source.

## Home and "Make room"

The **Home** page is the new landing page. It shows a search box (it opens
Find), where your space is (one bar by kind of file), a **Make room** list, your
Smart Collections, and recently changed files.

Make room merges everything the app can suggest into one list, and **each file
is counted once** (a video that is both old and a duplicate is not counted
twice). Every row says its rule in plain words:

| Rule | A file is suggested when |
|---|---|
| Old installers | `.exe/.msi/.msix/.appx/.iso/.img` in Downloads or Desktop, over 2 weeks old |
| Old screenshots | named like a screenshot (or in a Screenshots folder), over 3 months old |
| Big old videos | video over 100 MB, not opened or changed in 6 months |
| Forgotten downloads | in Downloads, not opened or changed in 3 months |
| Duplicate copies | extra copies from the duplicate finder (one verified copy is always kept; reviewed on its own page) |
| Temporary & cache files | from the Junk Cleaner (reviewed on its own page) |

Safety rules: only files inside your own Desktop, Documents, Downloads,
Pictures and Videos folders (also on OneDrive) can ever be suggested, never
hidden, package or app folders. **Files in your Tax, IDs, Insurance, Medical,
Money, Legal, Home, Education and Work collections, and any file with a PAN,
Aadhaar or card number, are never suggested**, however old; the page says how
many it left alone. Files that were already removed since the scan are not
offered. Reviewing a rule lists the exact files with a tick box each; removal
shows a preview, asks to confirm, and goes to the Recycle Bin.

Windows does not always record when a file is opened, so "not opened or
changed" uses the later of the two dates.

## Coming up: expiry and renewal reminders

While reading a document, the app looks for a **date after a keyword** such as
"valid till", "date of expiry", "renewal due", "premium due", "due date",
"warranty valid till", "policy period" or "lease end". Dates are read the Indian
way (day first: 05/04/2027 is 5 April); an impossible day/month falls back to
month first, "12/27" after an expiry word means the end of December 2027, and
two-digit years mean 20xx. Dates more than a year in the past, impossible dates
and dates more than 15 years ahead are ignored. **Only the date and a short
label ("Expires", "Premium due"...) are kept, never the text around them.**

The **Coming up** page (and a section on Home) merges those dates with
reminders you set yourself (the bell on any search result: tomorrow, in a week,
in a month, in 3 months, or a date). Items are grouped Overdue / Today / This
week / This month / Later. "I've dealt with this" hides one document date
(for example after you renewed); "Done" finishes a reminder. A document date
stays visible for 30 days after it passes; your own reminders stay until done.
Missing files are skipped.

Once a day, while the app is running (also minimised to the tray), one Windows
notification says how many things need attention. **It never names a file**,
because a lock screen is not private. It can be turned off on the Coming up
page. Reminders and dismissed dates are stored in the app's main database, so
**deleting the search index never loses a reminder**.

Limits: only documents the app can read (not scans without OCR); a wrong
keyword match is possible ("expires" in a terms-and-conditions paragraph), which
is why every date can be dismissed; the app can't remind you while it isn't
running at all (a Windows scheduled task is a possible later step).

## Privacy and safety

- **Local only.** Reading, indexing, the AI model and OCR all run on this PC.
  The model ships inside the installer; the app makes no internet connection
  for this feature. The search API needs the per-launch token like the rest
  of the app.
- **Read-only.** This feature never changes, moves or deletes your files.
- **Never indexed, whatever you choose:** Windows and Program Files, the
  app's own data, AppData and ProgramData, hidden and system folders,
  `node_modules`, `.git`, virtual environments and build folders, browser
  profiles (saved passwords and history), password-manager and wallet
  folders, `.ssh`/`.aws` and similar, and secret files such as `.env`,
  `*.pem`, `*.key`, `*.pfx`, `id_rsa*`, `*.kdbx`, `wallet.dat`. These files
  are not even listed by name.
- **OneDrive online-only files** are found by name but never opened, because
  opening one would make OneDrive download it.
- **You can exclude** any folder, set a size limit (default 50 MB per file;
  bigger files are found by name only), and turn OCR or meaning search off.
- **Deleting:** "Delete index" removes the single index file
  (`%LOCALAPPDATA%\WindowsStorageSense\content_index.db`) at once. Your
  folder choices are kept; indexing stays off until you start it again.

## Limits (honest list)

- **The small model is not magic.** It handles everyday questions well, but
  sometimes misses an obvious synonym (we add a few common ones by hand) and
  is weaker across languages than within one. Exact words always work.
- **Dates are file dates**, not dates written inside the document. "Last
  year" means "changed last year". If nothing matches, the page tells you how
  many files match without the filters.
- **Old formats** (.doc, .xls, .ppt), encrypted PDFs and Outlook .msg/.pst
  files are found by name only.
- **OCR** depends on Windows' installed OCR language packs. Windows OCR does
  not read Hindi or Malayalam script on most PCs (to be confirmed on a real
  PC). Only the first 30 scanned pages of a PDF are read.
- **First indexing takes time** with meaning search on: about 13 files (40
  passages) per second on a 2-core budget, so ~13 minutes for 10,000 typical
  documents. Words-only indexing is ~360 files per second.
- **Meaning search is held in memory** (about 0.8 KB per passage, ~80 MB for
  100,000 passages). Fine up to a few hundred thousand passages; beyond that,
  the planned upgrade is the `sqlite-vec` extension.
- **No live watching yet.** New files show up after the next run (every 6
  hours or on demand). A live watcher (ReadDirectoryChangesW) is a TODO.

## Performance (measured in the Linux dev container)

| Test | Result |
|---|---|
| 10,000 generated files (39 MB: txt, md, csv, docx, pdf), words only | first index 28 s (361 files/s), re-check with no changes 0.3 s, index 61 MB, search 41 ms median |
| 500 files with the real meaning model (2 threads) | 39 s (13 files/s, ~40 passages/s), index 8 MB, search 13 ms median |

Run it yourself: `cd backend && python -m content_search.bench --files 5000`
(add `--real` to use the model). Real Windows numbers depend on the disk and
CPU; see `WHATS_LEFT.md`. On Windows CI the installed app's self-check
loaded the model in under a second and Windows OCR read a test image
correctly.

## Background behaviour

- Runs in its own thread at low priority (Windows "background mode": lower CPU
  and disk priority; the backend process drops to below-normal while it
  works), sleeps briefly between files, and uses at most 2 CPU threads for the
  AI model.
- Pauses itself while Windows **battery saver** is on, and resumes after.
- Pause, resume and stop at any time; a stopped run forgets nothing.
- A file that fails to read (damaged, locked, too slow: 30 s limit) is noted
  and skipped; it never stops the run.

## The model decision

| | multilingual-e5-small (chosen) | paraphrase-multilingual-MiniLM-L12-v2 |
|---|---|---|
| Size (8-bit) | 118 MB + 17 MB tokenizer | 118 MB + 9 MB tokenizer |
| Languages | ~100, **including Malayalam** | ~50, Hindi yes, **no Malayalam** |
| Our 14-question test (EN/HI/ML) | 12/14 top hit (same as full-size model) | 10/14 |
| Speed (2 threads, ~360-token passages) | ~16 passages/s in that test | ~8 passages/s |
| License | MIT | Apache-2.0 |

We use the 8-bit export that works the same on every x86 CPU (an
alternative build tuned for newer Intel CPUs can lose accuracy on older ones).

**Installer size:** measured on Windows CI, the installer grew from 240 MB
to 337 MB (**+98 MB**): about 80 MB for the model and the rest for ONNX
Runtime, PDFium and the tokenizer. On disk the model takes 135 MB. If that is too much, the alternative is
"download once on first use" (about 80 MB, from Hugging Face, hash-checked,
only after the user agrees). That breaks the current "no outbound
connections" promise for one optional download, so it is Amal's decision;
only the bundled option is built.

## For developers

- Code: `backend/content_search/` (one module per step, listed in its
  `__init__.py`), routes in `content_search/api.py` under `/search/*`.
- The meaning model is behind an `Embedder` interface. Tests use a
  deterministic stub (`WSS_EMBEDDER=stub`); `tests/test_content_model.py`
  runs the real model only when it is present.
- `scripts/fetch-tools.py` downloads the model (pinned commit and SHA-256) to
  `backend/models/`; electron-builder copies it to `resources/models`.
- `main.exe --self-check out.json` checks FTS5, PDF reading, the model and
  OCR inside the frozen build; the Windows smoke test runs it after install.
- The File Explorer name search (`/explorer/search`) answers from the index
  when the index covers the folder (`"source": "index"`), and still walks the
  disk otherwise.
