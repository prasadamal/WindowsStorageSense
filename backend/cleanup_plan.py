"""
One honest "Make room" plan.

Several parts of the app find things you could remove (old installers,
forgotten downloads, duplicates, junk...). Shown separately their numbers
overlap: the same 2 GB video can be both "big and old" and "a duplicate".
This module runs every rule over one scan and counts each file **once**: a file
belongs to the first rule that claims it, in the order below (most specific
first).

Rules in plain words:

* **Old installers** - installers and disk images in Downloads or Desktop, older than 2 weeks.
* **Old screenshots** - screenshots older than 3 months.
* **Big old videos** - videos over 100 MB not opened or changed in 6 months.
* **Forgotten downloads** - files in Downloads not opened or changed in 3 months.
* **Duplicates** - extra copies (one verified copy is always kept; reviewed on its own page).
* **Junk** - temporary and cache files (reviewed on the Junk Cleaner page).

Safety:

* Only files inside the user's own library folders (Desktop, Documents,
  Downloads, Pictures, Videos, also on OneDrive) can be suggested, never
  hidden, package or app folders.
* Files that belong to *protected collections* (Tax, IDs, Insurance, Medical,
  Money, Legal, Home & Property, Education, Work) are never suggested, however
  old. The plan reports how many it left alone.
* Nothing here deletes anything. Removal goes through ``trash.py`` (Recycle
  Bin, dry run first).

Pure functions: the caller supplies the scan rows, "now" and the protected paths.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

import private_area
import safety

DAY = 86400
INSTALLER_EXTS = frozenset({".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".iso", ".img"})
VIDEO_EXTS = frozenset({".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".mpg", ".mpeg", ".flv", ".m2ts", ".3gp"})
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".heic"})
SCREENSHOT_PREFIXES = ("screenshot", "screen shot", "screen capture", "snip", "capture", "snapshot")

INSTALLER_AGE_DAYS = 14
SCREENSHOT_AGE_DAYS = 90
VIDEO_MIN_BYTES = 100 * 1024 * 1024
VIDEO_AGE_DAYS = 180
DOWNLOAD_AGE_DAYS = 90

# Collections whose files must never be suggested for clean-up.
PROTECTED_COLLECTIONS = ("Tax", "IDs & Certificates", "Insurance", "Legal & Government", "Home & Property",
                         "Medical", "Money & Bank", "Education", "Work & Career")

_RULE_EXTS = INSTALLER_EXTS | IMAGE_EXTS | VIDEO_EXTS

LIBRARY_NAMES = ("desktop", "documents", "downloads", "pictures", "videos")


@dataclass
class Ctx:
    now: float
    home: str
    libraries: tuple[str, ...]            # normalised library roots
    downloads: tuple[str, ...]
    desktop: tuple[str, ...]
    protected: frozenset[str]             # normalised paths


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def parse_ts(value) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def last_touched(row: dict) -> Optional[float]:
    """Latest of 'opened' and 'changed'. Windows does not always record opens, so both count."""
    stamps = [t for t in (parse_ts(row.get("last_accessed")), parse_ts(row.get("last_modified"))) if t is not None]
    return max(stamps) if stamps else None


def _within(norm_path: str, roots: Iterable[str]) -> bool:
    return any(norm_path == r or norm_path.startswith(r.rstrip("\\") + "\\") for r in roots)


def library_roots(home: str, env_onedrive: Optional[str] = None) -> tuple[str, ...]:
    roots = [os.path.join(home, n.capitalize()) for n in LIBRARY_NAMES]
    for base in {os.path.join(home, "OneDrive"), env_onedrive or ""}:
        if base:
            roots += [os.path.join(base, n.capitalize()) for n in LIBRARY_NAMES]
    return tuple(dict.fromkeys(safety.normalize(r) for r in roots))


def make_ctx(now: float, home: str, protected_paths: Iterable[str] = (), onedrive: Optional[str] = None) -> Ctx:
    libs = library_roots(home, onedrive)
    pick = lambda name: tuple(r for r in libs if r.rsplit("\\", 1)[-1] == name)  # noqa: E731
    return Ctx(now=now, home=home, libraries=libs, downloads=pick("downloads"), desktop=pick("desktop"),
               protected=frozenset(safety.normalize(p) for p in protected_paths))


def _hidden_part(norm_path: str, ctx: Ctx) -> bool:
    """True if the path passes through a hidden / package / app folder below its library root."""
    from content_search.rules import skip_dir_name
    for root in ctx.libraries:
        if norm_path.startswith(root.rstrip("\\") + "\\"):
            rest = norm_path[len(root):].strip("\\").split("\\")[:-1]
            return any(skip_dir_name(p) for p in rest)
    return True


def _ext(row: dict) -> str:
    return (row.get("extension") or os.path.splitext(row["name"])[1]).lower()


def _age_days(ctx: Ctx, row: dict) -> Optional[float]:
    t = last_touched(row)
    return None if t is None else (ctx.now - t) / DAY


# ---------------------------------------------------------------------------
# the rules (claims() already assumes a safe, unprotected, user-library file)
# ---------------------------------------------------------------------------

def _old_installer(ctx: Ctx, row: dict, norm: str) -> bool:
    age = _age_days(ctx, row)
    return (_ext(row) in INSTALLER_EXTS and age is not None and age >= INSTALLER_AGE_DAYS
            and _within(norm, ctx.downloads + ctx.desktop))


def _old_screenshot(ctx: Ctx, row: dict, norm: str) -> bool:
    age = _age_days(ctx, row)
    if _ext(row) not in IMAGE_EXTS or age is None or age < SCREENSHOT_AGE_DAYS:
        return False
    name = row["name"].casefold()
    return name.startswith(SCREENSHOT_PREFIXES) or "\\screenshots\\" in norm


def _big_old_video(ctx: Ctx, row: dict, norm: str) -> bool:
    age = _age_days(ctx, row)
    return (_ext(row) in VIDEO_EXTS and (row.get("size_bytes") or 0) >= VIDEO_MIN_BYTES
            and age is not None and age >= VIDEO_AGE_DAYS)


def _forgotten_download(ctx: Ctx, row: dict, norm: str) -> bool:
    age = _age_days(ctx, row)
    return age is not None and age >= DOWNLOAD_AGE_DAYS and _within(norm, ctx.downloads)


RULES: tuple[tuple[str, str, str, str, str, Callable], ...] = (
    ("old_installers", "Old installers", "📦",
     "Installers and disk images in Downloads or Desktop that are over 2 weeks old.", "paths", _old_installer),
    ("old_screenshots", "Old screenshots", "🖼️",
     "Screenshots you haven't touched for 3 months.", "paths", _old_screenshot),
    ("big_old_videos", "Big old videos", "🎞️",
     "Videos over 100 MB that you haven't opened or changed in 6 months.", "paths", _big_old_video),
    ("forgotten_downloads", "Forgotten downloads", "📥",
     "Files in Downloads you haven't opened or changed in 3 months.", "paths", _forgotten_download),
)
PAGE_RULES = (
    ("duplicates", "Duplicate copies", "🧬",
     "Extra copies of the same file. One verified copy is always kept.", "/duplicates"),
    ("junk", "Temporary & cache files", "🧹",
     "Temporary files, caches and crash reports that Windows and apps recreate.", "/junk"),
)


# ---------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------

def _item(row: dict, ctx: Ctx) -> dict:
    t = last_touched(row)
    return {"path": row["path"], "name": row["name"], "size": row.get("size_bytes") or 0,
            "folder": os.path.dirname(row["path"]),
            "age_days": None if t is None else int((ctx.now - t) // DAY),
            "last_touched": t}


def build_plan(rows: Iterable[dict], ctx: Ctx, duplicate_extras: Iterable[dict] = (),
               junk_bytes: int = 0, junk_count: int = 0, item_limit: int = 0,
               exists: Optional[Callable[[str], bool]] = None) -> dict:
    """``rows``: scanned files (path, name, extension, size_bytes, last_accessed, last_modified).

    ``duplicate_extras``: rows for the *extra* copies in duplicate groups.
    ``exists``: when given, files that are no longer on disk (removed since the scan) are skipped,
    so the plan never offers something that is already gone.
    Returns the plan; each file appears under at most one rule.
    """
    claimed: set[str] = set()
    found: dict[str, list[dict]] = {r[0]: [] for r in RULES}
    protected_hits: set[str] = set()
    private_dirs: dict[str, bool] = {}

    def private(path: str) -> bool:
        folder = os.path.dirname(path)
        if folder not in private_dirs:
            private_dirs[folder] = private_area.is_private(folder)
        return private_dirs[folder]

    def eligible(row: dict) -> Optional[str]:
        """Normalised path if the file may be suggested; None otherwise (records protected hits)."""
        path = row["path"]
        norm = safety.normalize(path)
        if not _within(norm, ctx.libraries) or _hidden_part(norm, ctx):
            return None
        if safety.check_modifiable(path) is not None or private(path):
            return None
        if norm in ctx.protected:
            protected_hits.add(norm)
            return None
        return norm

    for row in rows:
        if row.get("is_symlink"):
            continue
        # cheap pre-filter: only these kinds of file can ever match a rule
        if os.path.splitext(row["name"])[1].lower() not in _RULE_EXTS and "download" not in row["path"].casefold():
            continue
        # cheap pre-filter so protected-hit counting only covers files that a rule would have taken
        matched = None
        norm0 = safety.normalize(row["path"])
        for rid, _t, _e, _r, _a, fn in RULES:
            if fn(ctx, row, norm0):
                matched = rid
                break
        if matched is None:
            continue
        norm = eligible(row)
        if norm is None or norm in claimed or (exists is not None and not exists(row["path"])):
            continue
        claimed.add(norm)
        found[matched].append(row)

    dup_items = []
    for row in duplicate_extras:
        norm = safety.normalize(row["path"])
        if norm in claimed or norm in ctx.protected or not _within(norm, ctx.libraries) or private(row["path"]):
            if norm in ctx.protected:
                protected_hits.add(norm)
            continue
        if exists is not None and not exists(row["path"]):
            continue
        claimed.add(norm)
        dup_items.append(row)

    rules_out = []
    for rid, title, emoji, rule, action, _fn in RULES:
        items = sorted(found[rid], key=lambda r: -(r.get("size_bytes") or 0))
        rules_out.append({"id": rid, "title": title, "emoji": emoji, "rule": rule, "action": action,
                          "count": len(items), "bytes": sum(r.get("size_bytes") or 0 for r in items),
                          "items": [_item(r, ctx) for r in items[:item_limit]] if item_limit else []})
    for rid, title, emoji, rule, route in PAGE_RULES:
        if rid == "duplicates":
            count, size = len(dup_items), sum(r.get("size_bytes") or 0 for r in dup_items)
        else:
            count, size = junk_count, junk_bytes
        rules_out.append({"id": rid, "title": title, "emoji": emoji, "rule": rule, "action": route,
                          "count": count, "bytes": size, "items": []})
    rules_out = [r for r in rules_out if r["count"]]
    rules_out.sort(key=lambda r: -r["bytes"])
    return {"rules": rules_out,
            "total_bytes": sum(r["bytes"] for r in rules_out),
            "total_count": sum(r["count"] for r in rules_out),
            "protected_kept": len(protected_hits),
            "counted_once": True}


def rule_items(rows: Iterable[dict], ctx: Ctx, rule_id: str, limit: int = 500) -> list[dict]:
    """The files behind one reviewable rule, biggest first (same de-duplication as the plan)."""
    plan = build_plan(rows, ctx, item_limit=limit)
    for r in plan["rules"]:
        if r["id"] == rule_id:
            return r["items"]
    return []
