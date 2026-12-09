"""
Finding "this runs out on..." dates inside documents.

``extract_dates(text, now)`` looks for a keyword such as "valid till", "expiry
date", "renewal due", "due date", "warranty ends" or "policy period" followed
by a date, and returns the date with a short label ("Expires", "Renewal due",
"Payment due", "Warranty ends", "Policy ends"). It is a pure function.

Privacy: only the date and the label are kept, never the text around them.

Dates are read the Indian way (day first): 05/04/2026 is 5 April. A date such
as 04/25/2026 (impossible as day/month) is read month first. Two-digit years
mean 20xx. Card-style "12/27" after an expiry word means the end of that month.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Optional

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9

MAX_PER_FILE = 6
WINDOW = 60          # characters after a keyword in which its date must appear
PAST_YEARS = 1       # ignore dates more than this far in the past
FUTURE_YEARS = 15

# keyword -> (label, take_last_date)
KEYWORDS: tuple[tuple[str, str, bool], ...] = (
    ("date of expiry", "Expires", False), ("expiry date", "Expires", False), ("expiration date", "Expires", False),
    ("expires on", "Expires", False), ("expires", "Expires", False), ("expiry", "Expires", False),
    ("expire on", "Expires", False), ("valid till", "Valid until", False), ("valid upto", "Valid until", False),
    ("valid up to", "Valid until", False), ("valid until", "Valid until", False), ("valid through", "Valid until", False),
    ("valid thru", "Valid until", False), ("valid to", "Valid until", False), ("valid for use until", "Valid until", False),
    ("good thru", "Valid until", False), ("validity", "Valid until", True),
    ("renewal due", "Renewal due", False), ("due for renewal", "Renewal due", False), ("renew by", "Renewal due", False),
    ("next renewal", "Renewal due", False), ("renewal date", "Renewal due", False), ("renewal on", "Renewal due", False),
    ("premium due", "Premium due", False), ("next premium due", "Premium due", False),
    ("payment due", "Payment due", False), ("due date", "Payment due", False), ("due by", "Payment due", False),
    ("pay by", "Payment due", False), ("last date", "Last date", False), ("last date to pay", "Payment due", False),
    ("warranty ends", "Warranty ends", False), ("warranty expires", "Warranty ends", False),
    ("warranty valid till", "Warranty ends", False), ("warranty valid until", "Warranty ends", False),
    ("warranty period ends", "Warranty ends", False), ("under warranty until", "Warranty ends", False),
    ("policy period", "Policy ends", True), ("period of insurance", "Policy ends", True),
    ("policy end date", "Policy ends", False), ("policy expiry", "Policy ends", False),
    ("policy valid till", "Policy ends", False), ("end date", "Ends", False), ("lease end", "Lease ends", False),
    ("lease expires", "Lease ends", False), ("agreement ends", "Agreement ends", False),
    ("ends on", "Ends", False), ("expiring on", "Expires", False), ("submit before", "Due", False),
    ("apply before", "Due", False), ("deadline", "Deadline", False),
)
_KW_SORTED = sorted(KEYWORDS, key=lambda k: -len(k[0]))
_KW_RX = re.compile("|".join(re.escape(k[0]) for k in _KW_SORTED), re.I)
_KW_INFO = {k[0]: k for k in KEYWORDS}

_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DATE_RES = (
    ("ymd", re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")),
    ("dmy", re.compile(r"(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4}|\d{2})(?!\d)")),
    ("d_mon_y", re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s\-]+{_MON}\.?,?[\s\-]+(\d{{4}}|\d{{2}})(?!\d)", re.I)),
    ("mon_d_y", re.compile(rf"(?<![a-z]){_MON}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})(?!\d)", re.I)),
    ("mon_y", re.compile(rf"(?<![a-z\d]){_MON}\.?,?\s+(\d{{4}})(?!\d)", re.I)),
    ("m_y", re.compile(r"(?<![\d/])(\d{1,2})\s?/\s?(\d{4}|\d{2})(?![\d/])")),
)


@dataclass(frozen=True, order=True)
class FoundDate:
    day: date
    label: str


def _year(y: str) -> int:
    n = int(y)
    return 2000 + n if n < 100 else n


def _valid(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _eom(y: int, m: int) -> Optional[date]:
    return _valid(y, m, calendar.monthrange(y, m)[1]) if 1 <= m <= 12 else None


def _mon(name: str) -> int:
    key = name.lower().rstrip(".")
    return MONTHS.get(key) or MONTHS[key[:3]]


def _parse(kind: str, g: tuple) -> Optional[date]:
    if kind == "ymd":
        return _valid(int(g[0]), int(g[1]), int(g[2]))
    if kind == "dmy":
        a, b, y = int(g[0]), int(g[1]), _year(g[2])
        if b > 12 and a <= 12:          # 04/25/2026: month first
            a, b = b, a
        return _valid(y, b, a)
    if kind == "d_mon_y":
        return _valid(_year(g[2]), _mon(g[1]), int(g[0]))
    if kind == "mon_d_y":
        return _valid(int(g[2]), _mon(g[0]), int(g[1]))
    if kind == "mon_y":
        return _eom(int(g[1]), _mon(g[0]))
    if kind == "m_y":
        return _eom(_year(g[1]), int(g[0]))
    return None


def _dates_in(window: str) -> list[tuple[int, date]]:
    """(position, date) for every date in *window*, left to right, without overlaps."""
    found: list[tuple[int, int, date]] = []
    for kind, rx in _DATE_RES:
        for m in rx.finditer(window):
            d = _parse(kind, m.groups())
            if d is not None:
                found.append((m.start(), m.end(), d))
    found.sort(key=lambda t: (t[0], -(t[1] - t[0])))
    out, last_end = [], -1
    for start, end, d in found:
        if start >= last_end:
            out.append((start, d))
            last_end = end
    return out


def extract_dates(text: str, now: Optional[datetime] = None) -> list[FoundDate]:
    now = now or datetime.now(timezone.utc)
    lo = date(now.year - PAST_YEARS, now.month, 1)
    hi = date(now.year + FUTURE_YEARS, 12, 31)
    text = re.sub(r"\s+", " ", text)
    results: dict[tuple[date, str], FoundDate] = {}
    for m in _KW_RX.finditer(text):
        label, take_last = _KW_INFO[m.group(0).casefold()][1:]
        window = text[m.end():m.end() + WINDOW]
        # the date must start soon after the keyword, with only filler words between
        dates = [(pos, d) for pos, d in _dates_in(window) if pos <= 40 and not re.search(r"[.!?]\s", window[:pos])]
        if not dates:
            continue
        d = dates[-1][1] if take_last else dates[0][1]
        if lo <= d <= hi:
            results.setdefault((d, label), FoundDate(d, label))
    return sorted(results.values())[:MAX_PER_FILE]
