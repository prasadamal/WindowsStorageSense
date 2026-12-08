"""
"Coming up": things that run out, fall due or that you asked to be reminded of.

Two sources, merged into one list:

* **document dates**: dates the search index found inside files ("valid till",
  "renewal due"...), see dates.py;
* **your reminders**: "remind me about this file on...".

Reminders and dismissed dates live in the app's main database, not in the
search index, so deleting the search index never loses a reminder.

Notification text never names a file: the lock screen is not private.
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timezone
from typing import Iterable, Optional

DAY = 86400
HORIZON_DAYS = 90
OVERDUE_DOC_DAYS = 30        # an expired document date stays visible this long


def ensure_tables(conn) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS user_reminders (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            path    TEXT NOT NULL,
            name    TEXT NOT NULL,
            note    TEXT,
            at      REAL NOT NULL,
            done    INTEGER NOT NULL DEFAULT 0,
            created REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dismissed_dates (
            path  TEXT NOT NULL,
            ts    REAL NOT NULL,
            label TEXT NOT NULL,
            PRIMARY KEY (path, ts, label)
        );
    """)


def start_of_day(ts: float) -> float:
    d = datetime.fromtimestamp(ts, timezone.utc)
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()


def bucket_for(days: int) -> str:
    if days < 0:
        return "overdue"
    if days == 0:
        return "today"
    if days <= 7:
        return "week"
    if days <= 31:
        return "month"
    return "later"


def _doc_id(path: str, ts: float, label: str) -> str:
    return "doc:" + hashlib.blake2b(f"{path}|{ts}|{label}".encode(), digest_size=8).hexdigest()


def build_coming_up(doc_dates: Iterable[dict], reminders: Iterable[dict], dismissed: Iterable[tuple],
                    now: float, horizon_days: int = HORIZON_DAYS, exists=os.path.exists) -> list[dict]:
    """Merge both sources, drop dismissed/finished/missing ones, sort soonest first.

    ``doc_dates``: {ts, label, path, name, collections}; ``reminders``: {id, path, name, note, at, done};
    ``dismissed``: (path, ts, label). Dates are compared by calendar day (UTC midnight).
    """
    today = start_of_day(now)
    hidden = {(p, float(t), l) for p, t, l in dismissed}
    items: list[dict] = []
    for d in doc_dates:
        days = round((d["ts"] - today) / DAY)
        if days > horizon_days or days < -OVERDUE_DOC_DAYS:
            continue
        if (d["path"], float(d["ts"]), d["label"]) in hidden or not exists(d["path"]):
            continue
        items.append({"id": _doc_id(d["path"], d["ts"], d["label"]), "source": "document", "title": d["name"],
                      "label": d["label"], "ts": d["ts"], "days": days, "bucket": bucket_for(days),
                      "path": d["path"], "collections": d.get("collections", []), "note": None})
    for r in reminders:
        if r["done"]:
            continue
        days = round((start_of_day(r["at"]) - today) / DAY)
        if days > horizon_days:
            continue
        items.append({"id": f"rem:{r['id']}", "source": "reminder", "title": r["name"], "label": "Reminder",
                      "ts": start_of_day(r["at"]), "days": days, "bucket": bucket_for(days), "path": r["path"],
                      "collections": [], "note": r.get("note")})
    items.sort(key=lambda i: (i["ts"], i["title"].casefold()))
    return items


def summary(items: list[dict]) -> dict:
    out = {"overdue": 0, "today": 0, "week": 0, "month": 0, "later": 0}
    for i in items:
        out[i["bucket"]] += 1
    out["needs_attention"] = out["overdue"] + out["today"] + out["week"]
    return out


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------------------
# database access
# ---------------------------------------------------------------------------

def add_reminder(conn, path: str, name: str, at: float, note: Optional[str] = None) -> int:
    ensure_tables(conn)
    cur = conn.execute("INSERT INTO user_reminders(path, name, note, at, created) VALUES (?,?,?,?,?)",
                       (path, name, (note or "")[:200] or None, start_of_day(at), time.time()))
    conn.commit()
    return cur.lastrowid


def list_reminders(conn) -> list[dict]:
    ensure_tables(conn)
    return [dict(r) for r in conn.execute("SELECT * FROM user_reminders WHERE done=0 ORDER BY at")]


def finish_reminder(conn, reminder_id: int) -> bool:
    ensure_tables(conn)
    cur = conn.execute("UPDATE user_reminders SET done=1 WHERE id=?", (reminder_id,))
    conn.commit()
    return cur.rowcount > 0


def dismiss_date(conn, path: str, ts: float, label: str) -> None:
    ensure_tables(conn)
    conn.execute("INSERT OR IGNORE INTO dismissed_dates VALUES (?,?,?)", (path, float(ts), label))
    conn.commit()


def dismissed_dates(conn) -> list[tuple]:
    ensure_tables(conn)
    return [(r[0], r[1], r[2]) for r in conn.execute("SELECT path, ts, label FROM dismissed_dates")]
