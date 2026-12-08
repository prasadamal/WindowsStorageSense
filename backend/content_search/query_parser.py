"""
Understanding a typed question: "rent agreement my landlord sent last year",
"the PDF with my PAN number", "big videos in Downloads".

``parse()`` is a pure function (the current time is passed in) that splits a
query into:

* filters: file types, a date range, a folder, a size range;
* ``text``: what is left, for meaning search;
* ``terms``: the useful words, for keyword search;
* ``chips``: one removable chip per understood filter, for the UI.

The UI sends back the keys of chips the user removed (``ignore``) and the
filter is dropped while the words stay in the search.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Optional

KIND_EXTS = {
    "pdf": {".pdf"},
    "image": {".jpg", ".jpeg", ".jfif", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif",
              ".tiff", ".avif", ".dng", ".cr2", ".nef", ".arw", ".raw", ".svg"},
    "word": {".docx", ".docm", ".dotx", ".doc", ".odt", ".rtf"},
    "spreadsheet": {".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".ods"},
    "presentation": {".pptx", ".pptm", ".ppt", ".ppsx", ".odp", ".key"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".mpg", ".mpeg", ".3gp", ".ts"},
    "audio": {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma", ".amr"},
    "email": {".eml", ".msg"},
    "archive": {".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".iso"},
    "text": {".txt", ".md", ".log", ".rtf"},
}
KIND_LABELS = {"pdf": "PDFs", "image": "Photos & images", "word": "Word documents",
               "spreadsheet": "Spreadsheets", "presentation": "Slides", "video": "Videos",
               "audio": "Audio", "email": "Emails", "archive": "Archives", "text": "Text files"}

# word -> kind. Multi-word phrases are matched before single words.
KIND_WORDS = {
    "pdf": "pdf", "pdfs": "pdf",
    "photo": "image", "photos": "image", "picture": "image", "pictures": "image", "pic": "image",
    "pics": "image", "image": "image", "images": "image", "screenshot": "image",
    "screenshots": "image", "jpg": "image", "jpeg": "image", "png": "image", "selfie": "image",
    "फोटो": "image", "तस्वीर": "image", "ഫോട്ടോ": "image", "ചിത്രം": "image",
    "docx": "word", "word document": "word", "word file": "word", "word doc": "word",
    "excel": "spreadsheet", "spreadsheet": "spreadsheet", "spreadsheets": "spreadsheet",
    "sheet": "spreadsheet", "sheets": "spreadsheet", "xlsx": "spreadsheet", "csv": "spreadsheet",
    "slides": "presentation", "slide": "presentation", "presentation": "presentation",
    "presentations": "presentation", "powerpoint": "presentation", "ppt": "presentation",
    "pptx": "presentation", "deck": "presentation",
    "video": "video", "videos": "video", "movie": "video", "movies": "video", "clip": "video",
    "clips": "video", "वीडियो": "video", "വീഡിയോ": "video",
    "song": "audio", "songs": "audio", "music": "audio", "audio": "audio", "mp3": "audio",
    "recording": "audio", "voice note": "audio",
    "email": "email", "emails": "email", "mail": "email", "eml": "email",
    "zip": "archive", "archive": "archive", "archives": "archive",
    "text file": "text", "txt": "text",
}
# Words kept for searching even though they also set a filter (filenames say "Screenshot 2024...").
KEEP_WORDS = {"screenshot", "screenshots", "selfie", "recording", "voice note"}

FOLDER_NAMES = {"downloads": "Downloads", "download": "Downloads", "desktop": "Desktop",
                "documents": "Documents", "pictures": "Pictures", "videos": "Videos",
                "music": "Music", "onedrive": "OneDrive"}

MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
MONTHS.pop("may", None)
MONTHS["may"] = 5  # (also a verb; only used after "in"/"from" or next to a year, see below)
UNITS = {"day": 1, "days": 1, "week": 7, "weeks": 7, "month": 30, "months": 30, "year": 365, "years": 365}

STOPWORDS = set("""
a an the my me i we our you your his her their it its this that these those with without of for to
from in on at by about into and or is are was were be been do does did have has had any some all
find show get give open search where which what who whom whose when how please file files document
documents doc docs thing stuff one sent send received got gave there here containing contains
contain has called named saying says mentions mention mentioning
""".split())

# \w alone misses the vowel signs of Indian scripts, which would cut words apart.
_LETTER = r"\w\u0900-\u0DFF\u200c\u200d"
WORD_RE = re.compile(rf"[{_LETTER}][{_LETTER}'\-.@]*")

# Everyday words for the same document, used as extra keyword terms (the
# meaning model covers far more, but a small model misses some of these).
SYNONYMS = {
    "payslip": ["salary", "slip", "pay"], "pay slip": ["payslip", "salary"], "salary slip": ["payslip"],
    "rent agreement": ["lease", "tenancy", "rental"], "lease": ["rent", "rental", "tenancy"],
    "rental": ["rent", "lease"], "tenancy": ["lease", "rent"],
    "resume": ["cv", "biodata", "curriculum"], "cv": ["resume", "biodata"], "biodata": ["resume", "cv"],
    "wifi": ["wi-fi", "wireless", "router"], "wi-fi": ["wifi", "router"],
    "invoice": ["bill", "receipt"], "bill": ["invoice", "receipt"], "receipt": ["invoice", "bill"],
    "marksheet": ["marks", "grade", "result"], "marks": ["marksheet", "grade"],
    "aadhaar": ["aadhar", "uidai"], "aadhar": ["aadhaar", "uidai"],
    "pan": ["permanent account number"], "passport": ["visa"], "emi": ["loan", "instalment", "installment"],
    "insurance": ["policy", "premium"], "prescription": ["doctor", "medicine", "rx"],
    "ticket": ["pnr", "booking"], "itr": ["income tax", "return"], "form 16": ["tds", "salary"],
}

SIZE_UNITS = {"kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}


@dataclass
class ParsedQuery:
    raw: str
    text: str = ""
    terms: list[str] = field(default_factory=list)
    extra_terms: list[str] = field(default_factory=list)   # synonyms: matched, never required
    kinds: list[str] = field(default_factory=list)
    exts: list[str] = field(default_factory=list)
    date_from: Optional[float] = None
    date_to: Optional[float] = None
    folder: Optional[str] = None
    min_size: Optional[int] = None
    max_size: Optional[int] = None
    chips: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def has_filters(self) -> bool:
        return bool(self.exts or self.date_from or self.date_to or self.folder
                    or self.min_size or self.max_size)


def _ts(d: datetime) -> float:
    return d.timestamp()


def _month_range(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1)
    end = datetime(year + (month == 12), month % 12 + 1, 1)
    return start, end


def _human_size(n: int) -> str:
    for unit, size in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if n >= size:
            v = n / size
            return f"{v:.0f} {unit}" if v >= 10 or v == int(v) else f"{v:.1f} {unit}"
    return f"{n} bytes"


class _Text:
    """The query being consumed: matched spans are blanked out."""

    def __init__(self, raw: str):
        self.s = " " + raw + " "

    def take(self, pattern: str, keep: bool = False):
        m = re.search(pattern, self.s, re.I)
        if m and not keep:
            self.s = self.s[:m.start()] + " " * (m.end() - m.start()) + self.s[m.end():]
        return m


def parse(raw: str, now: Optional[datetime] = None, ignore: Iterable[str] = (),
          extra_folders: Iterable[str] = ()) -> ParsedQuery:
    now = now or datetime.now()
    ignore = set(ignore)
    q = ParsedQuery(raw=raw)
    t = _Text(re.sub(r"\s+", " ", raw.strip()))
    semantic = _Text(t.s)  # meaning text: drop filter phrases, keep the rest as typed

    def chip(key: str, kind: str, label: str) -> bool:
        if key in ignore:
            return False
        q.chips.append({"key": key, "type": kind, "label": label})
        return True

    # ---- file types --------------------------------------------------------
    words = sorted(KIND_WORDS, key=len, reverse=True)
    seen_kinds: list[str] = []
    for w in words:
        pat = r"(?<![\w@.-])" + re.escape(w) + r"(?![\w@-])"  # not inside an address like mail@x
        keep = w in KEEP_WORDS
        while True:
            m = t.take(pat, keep=keep)
            if not m:
                break
            if not keep:
                semantic.take(pat)
            kind = KIND_WORDS[w]
            if kind not in seen_kinds:
                seen_kinds.append(kind)
            if keep:
                break
    for kind in seen_kinds:
        if chip("kind:" + kind, "kind", KIND_LABELS[kind]):
            q.kinds.append(kind)
            q.exts.extend(sorted(KIND_EXTS[kind]))

    # ---- dates ---------------------------------------------------------------
    date_from = date_to = None
    label = None
    today = datetime(now.year, now.month, now.day)
    month_re = "|".join(sorted(MONTHS, key=len, reverse=True))
    def last_month(m):
        y, mo = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
        return (*_month_range(y, mo), "Last month")

    # (pattern, make(match) -> (start, end, label), keep the words for searching)
    rules = [
        (r"\b(?:from |since )?today\b", lambda m: (today, today + timedelta(days=1), "Today"), False),
        (r"\b(?:from )?yesterday\b", lambda m: (today - timedelta(days=1), today, "Yesterday"), False),
        (r"\b(?:in |from |during )?(?:the )?(?:last|past) (\d{1,3}) (days?|weeks?|months?|years?)\b",
         lambda m: (today - timedelta(days=int(m.group(1)) * UNITS[m.group(2).lower()]),
                    None, f"Last {m.group(1)} {m.group(2).lower()}"), False),
        (r"\b(?:from |in |during )?(?:the )?this week\b",
         lambda m: (today - timedelta(days=today.weekday()), None, "This week"), False),
        (r"\b(?:from |in |during )?(?:the )?(?:last|previous|past) week\b",
         lambda m: (today - timedelta(days=today.weekday() + 7),
                    today - timedelta(days=today.weekday()), "Last week"), False),
        (r"\b(?:from |in |during )?(?:the )?this month\b",
         lambda m: (datetime(now.year, now.month, 1), None, "This month"), False),
        (r"\b(?:from |in |during )?(?:the )?(?:last|previous|past) month\b", last_month, False),
        (r"\b(?:from |in |during )?(?:the )?this year\b",
         lambda m: (datetime(now.year, 1, 1), None, f"This year ({now.year})"), False),
        (r"\b(?:from |in |during )?(?:the )?(?:last|previous|past) year\b",
         lambda m: (datetime(now.year - 1, 1, 1), datetime(now.year, 1, 1), f"Last year ({now.year - 1})"), False),
        (r"\b(?:recent|recently|lately|latest|newest)\b",
         lambda m: (today - timedelta(days=30), None, "Last 30 days"), False),
        # Months and years also appear inside documents ("salary slip March 2024"):
        # they filter by date *and* stay in the search.
        (rf"\b(?:in |from |during |of )?({month_re})\.? ((?:19|20)\d\d)\b",
         lambda m: (*_month_range(int(m.group(2)), MONTHS[m.group(1).lower()]),
                    f"{calendar.month_name[MONTHS[m.group(1).lower()]]} {m.group(2)}"), True),
        (rf"\b(?:in |from |during )({month_re})\b",
         lambda m: _bare_month(MONTHS[m.group(1).lower()], now), True),
        (r"\b(?:in |from |during |of )?((?:19|20)\d\d)\b",
         lambda m: (datetime(int(m.group(1)), 1, 1), datetime(int(m.group(1)) + 1, 1, 1), m.group(1)), True),
    ]
    for pattern, make, keep_words in rules:
        m = t.take(pattern)
        if not m:
            continue
        if keep_words:
            q.terms.extend(g.lower() for g in m.groups() if g)
        else:
            semantic.take(pattern)
        date_from, date_to, label = make(m)
        break
    if label and chip("date", "date", label):
        q.date_from = _ts(date_from) if date_from else None
        q.date_to = _ts(date_to) if date_to else None

    # ---- folder --------------------------------------------------------------
    folder_names = dict(FOLDER_NAMES)
    for f in extra_folders:
        base = re.split(r"[\\/]", f.rstrip("\\/"))[-1]
        if base:
            folder_names.setdefault(base.lower(), base)
    names_re = "|".join(re.escape(n) for n in sorted(folder_names, key=len, reverse=True))
    fm = t.take(rf"\b(?:in|from|on|inside|under) (?:my |the )?({names_re})(?: folder)?\b")
    if fm:
        semantic.take(rf"\b(?:in|from|on|inside|under) (?:my |the )?({names_re})(?: folder)?\b")
        name = folder_names[fm.group(1).lower()]
        if chip("folder", "folder", f"In {name}"):
            q.folder = name

    # ---- size ---------------------------------------------------------------
    sm = t.take(r"\b(?:over|above|bigger than|larger than|more than|>)\s*(\d+(?:\.\d+)?)\s*(kb|mb|gb)\b")
    if sm:
        n = int(float(sm.group(1)) * SIZE_UNITS[sm.group(2).lower()])
        semantic.take(r"\b(?:over|above|bigger than|larger than|more than|>)\s*(\d+(?:\.\d+)?)\s*(kb|mb|gb)\b")
        if chip("size", "size", f"Over {_human_size(n)}"):
            q.min_size = n
    else:
        sm = t.take(r"\b(?:under|below|smaller than|less than|<)\s*(\d+(?:\.\d+)?)\s*(kb|mb|gb)\b")
        if sm:
            n = int(float(sm.group(1)) * SIZE_UNITS[sm.group(2).lower()])
            semantic.take(r"\b(?:under|below|smaller than|less than|<)\s*(\d+(?:\.\d+)?)\s*(kb|mb|gb)\b")
            if chip("size", "size", f"Under {_human_size(n)}"):
                q.max_size = n
        else:
            sm = t.take(r"\b(huge|biggest|largest|big|large|heavy)\b")
            if sm:
                semantic.take(r"\b(huge|biggest|largest|big|large|heavy)\b")
                n = 500 * 1024 ** 2 if sm.group(1).lower() == "huge" else 25 * 1024 ** 2
                if chip("size", "size", f"Over {_human_size(n)}"):
                    q.min_size = n

    # ---- what is left ----------------------------------------------------------
    q.text = re.sub(r"\s+", " ", semantic.s).strip(" ,.?!")
    for tok in WORD_RE.findall(t.s.lower()):
        tok = tok.strip("'.-")
        if not tok or tok in STOPWORDS or (len(tok) < 2 and not tok.isdigit()):
            continue
        for part in ([tok] + tok.split("-") if "-" in tok else [tok]):
            if part and part not in STOPWORDS and part not in q.terms:
                q.terms.append(part)
    if not q.text and q.terms:
        q.text = " ".join(q.terms)
    low = " " + " ".join(q.terms) + " "
    for key, alts in SYNONYMS.items():
        if f" {key} " in low:
            for alt in alts:
                for w in alt.split():
                    if w not in q.terms and w not in q.extra_terms:
                        q.extra_terms.append(w)
    return q


def _bare_month(month: int, now: datetime):
    """'in March' means the most recent March that has started."""
    year = now.year if month <= now.month else now.year - 1
    start, end = _month_range(year, month)
    return start, end, f"{calendar.month_name[month]} {year}"
