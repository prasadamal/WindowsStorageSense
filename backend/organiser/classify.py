"""What a file is, and which date it belongs to."""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Optional

PHOTO_EXTS = frozenset(".jpg .jpeg .jfif .png .heic .heif .webp .gif .bmp .tif .tiff .avif .dng .cr2 .cr3 .nef .arw .orf .rw2 .raf".split())
VIDEO_EXTS = frozenset(".mp4 .mkv .avi .mov .wmv .webm .m4v .mpg .mpeg .3gp .flv .m2ts .mts .ts".split())
MUSIC_EXTS = frozenset(".mp3 .m4a .aac .flac .wav .ogg .opus .wma .amr .aiff".split())
DOC_TYPES = {
    "PDFs": ".pdf",
    "Word": ".doc .docx .odt .rtf",
    "Spreadsheets": ".xls .xlsx .xlsm .ods .csv",
    "Presentations": ".ppt .pptx .odp",
    "Text and notes": ".txt .md",
}
_DOC_TYPE = {ext: t for t, exts in DOC_TYPES.items() for ext in exts.split()}
ARCHIVE_EXTS = frozenset(".zip .rar .7z .tar .gz .tgz .bz2 .xz".split())
INSTALLER_EXTS = frozenset(".exe .msi .msix .msixbundle .appx .appxbundle .iso .img".split())
EBOOK_EXTS = frozenset(".epub .mobi .azw .azw3 .djvu .cbz .cbr".split())
# Never organised, whatever the rules say: shortcuts, settings and app data files.
NEVER_EXTS = frozenset(".lnk .url .ini .pst .ost .nst .db .dat .sys .dll .tmp .crdownload .part .partial .!ut .lock".split())
NEVER_NAMES = frozenset({"desktop.ini", "thumbs.db", ".ds_store"})

_SCREENSHOT = re.compile(r"^(screenshot|screen shot|screen ?capture|snip|capture|scr_|screenshot_)", re.I)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]


def kind_of(name: str, folder: str = "") -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext in PHOTO_EXTS:
        if _SCREENSHOT.search(name) or "\\screenshots" in folder.casefold().replace("/", "\\"):
            return "screenshots"
        return "photos"
    if ext in VIDEO_EXTS:
        return "videos"
    if ext in MUSIC_EXTS:
        return "music"
    if ext in _DOC_TYPE:
        return "documents"
    if ext in ARCHIVE_EXTS:
        return "archives"
    if ext in INSTALLER_EXTS:
        return "installers"
    if ext in EBOOK_EXTS:
        return "ebooks"
    return "other"


def doc_type(name: str) -> str:
    return _DOC_TYPE.get(os.path.splitext(name)[1].lower(), "Other documents")


def never_touch(name: str) -> bool:
    low = name.casefold()
    return low in NEVER_NAMES or os.path.splitext(low)[1] in NEVER_EXTS or low.startswith("~$")


def photo_taken(path: str) -> Optional[float]:
    """Date the photo was taken (EXIF DateTimeOriginal), or None. Reads only the header."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".jfif", ".heic", ".heif", ".tif", ".tiff", ".webp"):
        return None
    try:
        from PIL import Image
        if ext in (".heic", ".heif"):
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except Exception:
                return None
        with Image.open(path) as im:
            exif = im.getexif()
            value = exif.get_ifd(0x8769).get(36867) or exif.get(306)   # DateTimeOriginal, DateTime
    except Exception:
        return None
    if not value:
        return None
    try:
        dt = datetime.strptime(str(value).strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return dt.timestamp() if 1990 <= dt.year <= 2100 else None


_NAME_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")


def name_date(name: str, now: Optional[float] = None) -> Optional[float]:
    """Date written in a camera/phone/screenshot file name: 'Screenshot 2025-02-01',
    'IMG-20240312-WA0001' (WhatsApp), 'IMG_20230101_120000', 'PXL_20240105_...'."""
    m = _NAME_DATE.search(name)
    if not m:
        return None
    try:
        ts = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12).timestamp()
    except ValueError:
        return None
    limit = (now if now is not None else datetime.now().timestamp()) + 86400
    return ts if ts <= limit else None


def date_parts(ts: float) -> dict:
    d = datetime.fromtimestamp(ts)
    return {"year": f"{d.year}", "month": f"{d.month:02d}", "month_name": MONTHS[d.month - 1]}
