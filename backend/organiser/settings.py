"""
Organiser settings: everything the user can choose, with safe defaults and
ready-made presets. Plain data (JSON-friendly) so the UI can edit it.
"""

from __future__ import annotations

import copy
from typing import Optional

ROLES = {
    "system": "Keep lean (Windows and programs)",
    "files": "My files",
    "media": "Photos, videos and music",
    "games": "Games",
    "untouched": "Don't use this drive",
}

KINDS = ("photos", "screenshots", "videos", "movies", "tv", "music", "documents", "archives", "installers",
         "game_installers", "ebooks", "other")
KIND_LABELS = {"photos": "Photos", "screenshots": "Screenshots", "videos": "Videos", "movies": "Movies",
               "tv": "TV shows", "game_installers": "Game installers", "music": "Music",
               "documents": "Documents", "archives": "Archives", "installers": "Installers",
               "ebooks": "E-books", "other": "Other files"}

# Folder layouts the user can pick per kind. {year} {month} {month_name} {type} {collection} {source}
LAYOUTS = {
    "photos": {"year_month": "Photos/{year}/{month} {month_name}", "year": "Photos/{year}", "flat": "Photos"},
    "screenshots": {"year": "Photos/Screenshots/{year}", "flat": "Photos/Screenshots"},
    "videos": {"year": "Videos/{year}", "year_month": "Videos/{year}/{month} {month_name}", "flat": "Videos"},
    "movies": {"flat": "Movies", "title": "Movies/{title}"},
    "tv": {"show": "TV Shows/{show}", "flat": "TV Shows"},
    "game_installers": {"flat": "Game installers"},
    "music": {"flat": "Music", "year": "Music/{year}"},
    "documents": {"collection": "Documents/{collection}", "type": "Documents/{type}",
                  "year": "Documents/{year}", "flat": "Documents"},
    "archives": {"flat": "Archives", "year": "Archives/{year}"},
    "installers": {"flat": "Installers", "year": "Installers/{year}"},
    "ebooks": {"flat": "Books"},
    "other": {"flat": "Other", "year": "Other/{year}"},
}

DEFAULTS: dict = {
    "drive_roles": {},                 # "D:\\": "games" ... (empty = suggested roles)
    "sources": None,                   # None = Desktop off, Documents, Downloads, Pictures, Videos, Music on
    "destination_folder": "My Files",  # created at the root of the target drive
    "layouts": {"photos": "year_month", "screenshots": "year", "videos": "year", "movies": "flat", "tv": "show",
                "game_installers": "flat", "music": "flat",
                "documents": "collection", "archives": "flat", "installers": "flat", "ebooks": "flat",
                "other": "flat"},
    "switches": {
        "move_off_system": True,       # move personal files off the system drive when a files drive exists
        "keep_folders_together": True, # existing folders move as one piece
        "skip_recent_days": 7,         # never touch files changed this recently
        "organise_other": False,       # unknown file types stay where they are
        "recycle_old_installers": False,
        "remove_empty_folders": True,  # folders emptied by the move (only those) are removed
        "use_photo_date": True,        # date taken (EXIF) instead of file date for photos
    },
    "rules": [],                       # custom rules, first match wins (see RULE_TEMPLATE)
    # What to look at: "libraries" (Documents, Downloads... as chosen in sources),
    # "deep" (also every drive given a job, except Windows, programs and games),
    # "custom" (also the folders listed here).
    "scan": {"mode": "libraries", "folders": []},
    # Folders the user marked private: moved whole to My Files\Private, never
    # previewed, never searched, hidden in File Explorer.
    "private_folders": [],
}

RULE_TEMPLATE = {
    "name": "", "enabled": True,
    "when": {"kinds": [], "extensions": [], "name_contains": "", "sources": [], "older_than_days": None,
             "newer_than_days": None, "larger_than_mb": None, "smaller_than_mb": None, "collections": []},
    "then": {"action": "keep", "to_role": None, "folder": None},   # keep | move | recycle
}

# One-click rule ideas shown in the UI ("zillion customisable ideas").
RULE_PRESETS = [
    {"id": "keep_desktop", "name": "Leave my Desktop exactly as it is",
     "when": {"sources": ["Desktop"]}, "then": {"action": "keep"}},
    {"id": "keep_pdfs", "name": "Don't move PDFs", "when": {"extensions": [".pdf"]}, "then": {"action": "keep"}},
    {"id": "keep_recent_month", "name": "Don't touch anything from the last 30 days",
     "when": {"newer_than_days": 30}, "then": {"action": "keep"}},
    {"id": "recycle_installers", "name": "Send installers older than 1 month to the Recycle Bin",
     "when": {"kinds": ["installers"], "older_than_days": 30}, "then": {"action": "recycle"}},
    {"id": "recycle_screenshots", "name": "Send screenshots older than 6 months to the Recycle Bin",
     "when": {"kinds": ["screenshots"], "older_than_days": 180}, "then": {"action": "recycle"}},
    {"id": "recycle_all_images", "name": "Send ALL photos and images to the Recycle Bin",
     "when": {"kinds": ["photos", "screenshots"]}, "then": {"action": "recycle"}, "danger": True},
    {"id": "big_videos_media", "name": "Put videos over 1 GB on the media drive",
     "when": {"kinds": ["videos"], "larger_than_mb": 1024}, "then": {"action": "move", "to_role": "media"}},
    {"id": "keep_work", "name": "Keep anything in my Work & Career collection where it is",
     "when": {"collections": ["Work & Career"]}, "then": {"action": "keep"}},
    {"id": "tax_folder", "name": "Put tax papers in a 'Tax' folder by year",
     "when": {"collections": ["Tax"]}, "then": {"action": "move", "folder": "Documents/Tax/{year}"}},
    {"id": "recycle_old_downloads", "name": "Send Downloads untouched for a year to the Recycle Bin",
     "when": {"sources": ["Downloads"], "older_than_days": 365}, "then": {"action": "recycle"}},
    {"id": "music_keep", "name": "Leave my music alone", "when": {"kinds": ["music"]}, "then": {"action": "keep"}},
    {"id": "archives_recycle", "name": "Send zip/rar files older than a year to the Recycle Bin",
     "when": {"kinds": ["archives"], "older_than_days": 365}, "then": {"action": "recycle"}},
]

# Ready-made styles: "easy to use".
STYLES = {
    "tidy": {"name": "Tidy (recommended)", "description": "Move my files off C, keep my folders together, photos by year and month.",
             "patch": {}},
    "photos_first": {"name": "Photo lover", "description": "Photos and videos by year and month on the media drive; documents by type.",
                     "patch": {"layouts": {"photos": "year_month", "videos": "year_month", "documents": "type"}}},
    "by_year": {"name": "Everything by year", "description": "Every kind of file in a folder per year.",
                "patch": {"layouts": {"photos": "year", "videos": "year", "documents": "year", "music": "year",
                                      "archives": "year", "installers": "year", "other": "year"}}},
    "minimal": {"name": "Just tidy, don't move drives", "description": "Sort files into folders on the same drive; nothing moves to other drives.",
                "patch": {"switches": {"move_off_system": False}}},
    "deep_clean": {"name": "Organise and clear out", "description": "Tidy, and send old installers and very old downloads to the Recycle Bin.",
                   "patch": {"switches": {"recycle_old_installers": True},
                             "rules": [{"name": "Send Downloads untouched for a year to the Recycle Bin",
                                        "when": {"sources": ["Downloads"], "older_than_days": 365},
                                        "then": {"action": "recycle"}}]}},
}


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def normalise_rule(rule: dict) -> dict:
    r = _merge(RULE_TEMPLATE, {k: v for k, v in rule.items() if k in ("name", "enabled", "when", "then")})
    r["then"]["action"] = r["then"].get("action") if r["then"].get("action") in ("keep", "move", "recycle") else "keep"
    r["when"]["extensions"] = [e.lower() if e.startswith(".") else "." + e.lower() for e in r["when"].get("extensions") or [] if e]
    r["when"]["kinds"] = [k for k in r["when"].get("kinds") or [] if k in KINDS]
    if r["then"].get("to_role") not in (None, "files", "media", "games", "system"):
        r["then"]["to_role"] = None
    return r


def resolve(stored: Optional[dict], style: Optional[str] = None) -> dict:
    """Defaults + chosen style + what the user saved, cleaned up."""
    s = _merge(DEFAULTS, STYLES.get(style or "", {}).get("patch", {}))
    s = _merge(s, stored or {})
    s["rules"] = [normalise_rule(r) for r in s.get("rules") or []]
    for kind in KINDS:
        if s["layouts"].get(kind) not in LAYOUTS[kind]:
            s["layouts"][kind] = DEFAULTS["layouts"][kind]
    sw = s["switches"]
    sw["skip_recent_days"] = max(0, min(365, int(sw.get("skip_recent_days") or 0)))
    s["destination_folder"] = (str(s.get("destination_folder") or "My Files").strip().strip("\\/") or "My Files")[:60]
    scan = s.get("scan") or {}
    s["scan"] = {"mode": scan.get("mode") if scan.get("mode") in ("libraries", "deep", "custom") else "libraries",
                 "folders": [str(f) for f in scan.get("folders") or [] if f][:50]}
    s["private_folders"] = [str(f) for f in s.get("private_folders") or [] if f][:50]
    return s
