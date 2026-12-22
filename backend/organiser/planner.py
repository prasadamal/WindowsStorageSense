"""
Turning files + settings into a plan. Pure: no disk writes, easy to test.

Order of decisions for each item (first that applies wins):

1. changed within ``skip_recent_days`` -> keep (you may be working on it);
2. the user's custom rules, top to bottom;
3. switches (e.g. recycle old installers);
4. unknown file types -> keep, unless "organise other files" is on;
5. otherwise -> move into the layout chosen for its kind, on the drive whose
   role fits (media drive for photos/videos/music, else the files drive). With
   no other drive, or "don't move drives", files are tidied inside the user's
   own library folders on the same drive.

Each move checks: the destination is allowed (safety.py), the name is free
(else "name (2).ext"), and the target drive keeps a reserve of free space.
"""

from __future__ import annotations

import ntpath
import os
import re
from collections import defaultdict
from typing import Iterable, Optional

import safety

from .classify import date_parts, doc_type
from .settings import KIND_LABELS, LAYOUTS
from .understand import FOLDER_PLACES, FOLDER_TYPE_LABELS

DAY = 86400
RESERVE_FRACTION = 0.05
RESERVE_MIN = 2 * 1024 ** 3
IN_PLACE_BASE = {"photos": "Pictures", "screenshots": "Pictures", "videos": "Videos", "music": "Music"}
UNIT_FOLDER = {"Documents": "Documents", "Pictures": "Photos", "Videos": "Videos", "Music": "Music",
               "Downloads": "Downloads", "Desktop": "Desktop"}
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def clean_segment(seg: str) -> str:
    seg = _BAD.sub("-", seg).strip().rstrip(".")
    if not seg or safety.validate_file_name(seg):
        seg = "Folder"
    return seg[:80]


def drive_for(path: str, drives: list[dict]) -> Optional[dict]:
    n = safety.normalize(path)
    best = None
    for d in drives:
        r = safety.normalize(d["root"]).rstrip("\\")
        if n == r or n.startswith(r + "\\"):
            if best is None or len(r) > len(safety.normalize(best["root"]).rstrip("\\")):
                best = d
    return best


def _target_drive(drives: list[dict], role: str) -> Optional[dict]:
    for want in ((role, "files") if role == "media" else (role,)):
        for d in drives:
            if d.get("role") == want:
                return d
    return None


def fill(template: str, item: dict, collections: list[str]) -> list[str]:
    parts = date_parts(item["date"])
    values = {**parts, "type": doc_type(item["name"]), "source": item.get("source", ""),
              "collection": collections[0] if collections else doc_type(item["name"]),
              "show": item.get("show") or "Other shows", "title": item.get("title") or "Other films"}
    out = []
    for seg in template.split("/"):
        try:
            seg = seg.format(**values)
        except (KeyError, IndexError, ValueError):
            pass
        out.append(clean_segment(seg))
    return out


def _matches(when: dict, item: dict, collections: list[str], now: float) -> bool:
    age = (now - item["mtime"]) / DAY
    mb = item["size"] / (1024 * 1024)
    if when.get("kinds") and item["kind"] not in when["kinds"]:
        return False
    if when.get("extensions") and os.path.splitext(item["name"])[1].lower() not in when["extensions"]:
        return False
    if when.get("name_contains") and when["name_contains"].casefold() not in item["name"].casefold():
        return False
    if when.get("sources") and item.get("source") not in when["sources"]:
        return False
    if when.get("older_than_days") is not None and age < when["older_than_days"]:
        return False
    if when.get("newer_than_days") is not None and age > when["newer_than_days"]:
        return False
    if when.get("larger_than_mb") is not None and mb < when["larger_than_mb"]:
        return False
    if when.get("smaller_than_mb") is not None and mb > when["smaller_than_mb"]:
        return False
    if when.get("collections") and not set(when["collections"]) & set(collections):
        return False
    return True


def _unique(path: str, taken: set, exists) -> str:
    base, ext = os.path.splitext(path)
    cand, n = path, 2
    while safety.normalize(cand) in taken or exists(cand):
        cand = f"{base} ({n}){ext}"
        n += 1
    return cand


def build_plan(items: Iterable[dict], drives: list[dict], settings: dict, home: str, now: float,
               collections: Optional[dict] = None, libraries: Optional[dict] = None,
               exists=os.path.exists, left_alone: Iterable[dict] = ()) -> dict:
    """``drives``: [{root, role, free, total, label}]. ``libraries``: {"Pictures": path, ...} for in-place tidying.

    Returns {"ops": [...], "summary": {...}}. Keep-ops are listed too so the UI
    can show why something stays.
    """
    collections = collections or {}
    sw = settings["switches"]
    sep = "\\" if "\\" in home or re.match(r"^[A-Za-z]:", home) else os.sep
    join = ntpath.join if sep == "\\" else os.path.join
    libraries = libraries or {name: join(home, name) for name in ("Documents", "Pictures", "Videos", "Music")}
    system = next((d for d in drives if d.get("role") == "system"), None) or drive_for(home, drives)  # noqa: F841
    files_drive = _target_drive(drives, "files")
    move_drives = bool(sw.get("move_off_system", True)) and files_drive is not None

    budget = {d["root"]: max(0, (d.get("free") or 0) - max(RESERVE_MIN, RESERVE_FRACTION * (d.get("total") or 0)))
              for d in drives}
    taken: set[str] = set()
    ops: list[dict] = []
    recent_cut = now - sw.get("skip_recent_days", 7) * DAY

    def default_role(kind: str) -> str:
        if kind in ("photos", "screenshots", "videos", "music", "movies", "tv"):
            return "media"
        return "games" if kind == "game_installers" else "files"

    def base_for(kind: str, role: Optional[str]) -> tuple[Optional[str], bool]:
        """(folder under which the layout path goes, cross-drive?)"""
        if role == "system":
            return None, False   # "keep on this PC's drive": tidy inside the user's own library folders
        if move_drives:
            want = role or default_role(kind)
            drive = _target_drive(drives, want) or (_target_drive(drives, "files") if want == "games" else None)
            if drive is not None:
                return join(drive["root"], clean_segment(settings["destination_folder"])), True
        return None, False

    def dest_for(item: dict, cols: list[str], role: Optional[str], folder: Optional[str]) -> Optional[str]:
        kind = item["kind"]
        base, _ = base_for(kind, role)
        if item.get("unit"):
            place = FOLDER_PLACES.get(item.get("folder_type") or "")
            if place and not folder:
                base, _ = base_for(kind, role or place[1])
                rel = [clean_segment(x) for x in place[0].split("/")] + [clean_segment(item["name"])]
            elif folder:
                rel = fill(folder, item, cols) + [clean_segment(item["name"])]
            else:
                rel = [UNIT_FOLDER.get(item.get("source"), "Folders"), clean_segment(item["name"])]
            if base is None:
                return None      # folders already in a library stay put when tidying in place
            return join(base, *rel)
        template = folder or LAYOUTS[kind][settings["layouts"][kind]]
        segs = fill(template, item, cols)
        if base is None:
            lib = libraries.get(IN_PLACE_BASE.get(kind, "Documents"))
            if not lib:
                return None
            segs = segs[1:] if len(segs) > 1 else []
            return join(lib, *segs, item["name"])
        return join(base, *segs, item["name"])

    for item in items:
        cols = collections.get(item["path"], [])
        op = {"src": item["path"], "name": item["name"], "size": item["size"], "kind": item["kind"],
              "folder_type": item.get("folder_type"),
              "unit": item.get("unit", False), "file_count": item.get("file_count", 1),
              "source": item.get("source"), "dst": None, "action": "keep", "rule": None, "reason": None,
              "mtime": item["mtime"], "source_root": item.get("source_root"), "src_drive": (drive_for(item["path"], drives) or {}).get("root")}
        decision = None
        if item.get("folder_type") == "private":
            decision = ("move", None, None, "private folder")   # chosen by the user; no rule applies
        elif item["mtime"] > recent_cut:
            decision = ("keep", None, None, "changed in the last %d days" % sw.get("skip_recent_days", 7))
        if decision is None and not (item.get("unit") and item.get("folder_type") == "private"):
            for rule in settings.get("rules", []):
                if rule.get("enabled", True) and _matches(rule["when"], item, cols, now):
                    t = rule["then"]
                    decision = (t["action"], t.get("to_role"), t.get("folder"), "rule: " + (rule.get("name") or "custom rule"))
                    break
        if decision is None and sw.get("recycle_old_installers") and item["kind"] == "installers" \
                and now - item["mtime"] > 30 * DAY and not item.get("unit"):
            decision = ("recycle", None, None, "installer older than a month")
        if decision is None and item["kind"] == "other" and not sw.get("organise_other") and not item.get("unit"):
            decision = ("keep", None, None, "unknown file type")
        if decision is None:
            what = FOLDER_TYPE_LABELS.get(item.get("folder_type") or "") if item.get("unit") else None
            decision = ("move", None, None, "organise " + (what or KIND_LABELS.get(item["kind"], "files")).lower())

        action, role, folder, reason = decision
        op["reason"] = reason
        if action == "recycle":
            if safety.check_modifiable(item["path"]) is None:
                op["action"] = "recycle"
            else:
                op["reason"] = "protected location"
        elif action == "move":
            dst = dest_for(item, cols, role, folder)
            if dst is None:
                op["reason"] = ("folders stay where they are when nothing moves to another drive"
                                if item.get("unit") else "already in its library folder")
            elif safety.normalize(os.path.dirname(dst)) == safety.normalize(os.path.dirname(item["path"])):
                op["reason"] = "already in the right place"
            elif safety.check_destination(dst) or safety.check_modifiable(item["path"]):
                op["reason"] = "protected location"
            else:
                src_drive, dst_drive = drive_for(item["path"], drives), drive_for(dst, drives)
                cross = (src_drive or {}).get("root") != (dst_drive or {}).get("root")
                if cross and dst_drive is not None and budget.get(dst_drive["root"], 0) < item["size"]:
                    op["reason"] = f"not enough free space on {dst_drive.get('label') or dst_drive['root']}"
                else:
                    if cross and dst_drive is not None:
                        budget[dst_drive["root"]] -= item["size"]
                    dst = _unique(dst, taken, exists)
                    taken.add(safety.normalize(dst))
                    op.update(action="move", dst=dst, cross_drive=cross, dst_drive=(dst_drive or {}).get("root"))
        ops.append(op)

    return {"ops": ops, "summary": summarise(ops, drives), "left_alone": list(left_alone)}


def summarise(ops: list[dict], drives: list[dict]) -> dict:
    by_action = {a: {"count": 0, "files": 0, "bytes": 0} for a in ("move", "recycle", "keep")}
    folders: dict[str, dict] = defaultdict(lambda: {"count": 0, "bytes": 0})
    reasons: dict[str, int] = defaultdict(int)
    flow = {d["root"]: {"incoming": 0, "outgoing": 0} for d in drives}
    for op in ops:
        a = by_action[op["action"]]
        a["count"] += 1
        a["files"] += op.get("file_count", 1)
        a["bytes"] += op["size"]
        if op["action"] == "keep":
            reasons[op["reason"] or "kept"] += 1
        if op["action"] == "move":
            parent = os.path.dirname(op["dst"]) if not op["unit"] else op["dst"]
            folders[parent]["count"] += 1
            folders[parent]["bytes"] += op["size"]
            if op.get("cross_drive"):
                if op.get("dst_drive") in flow:
                    flow[op["dst_drive"]]["incoming"] += op["size"]
                if op.get("src_drive") in flow:
                    flow[op["src_drive"]]["outgoing"] += op["size"]
        if op["action"] == "recycle" and op.get("src_drive") in flow:
            # the Recycle Bin keeps it on the same drive until emptied; shown as space you can get back
            flow[op["src_drive"]]["outgoing"] += op["size"]
    drive_rows = []
    for d in drives:
        f = flow[d["root"]]
        free = d.get("free") or 0
        drive_rows.append({**d, **f, "free_after": free + f["outgoing"] - f["incoming"]})
    top = sorted(({"folder": k, **v} for k, v in folders.items()), key=lambda x: -x["bytes"])
    return {"by_action": by_action, "folders": top, "kept_reasons": dict(reasons), "drives": drive_rows}


# ---------------------------------------------------------------------------
# Games: never moved file by file; the plan explains how
# ---------------------------------------------------------------------------

GAME_STEPS = {
    "Steam": "In Steam: Settings > Storage > add a library folder on {drive}, then select the game and choose Move.",
    "Xbox": "In Windows: Settings > Apps > Installed apps > the game > ... > Move, then pick {drive}.",
    "GOG": "In GOG Galaxy: open the game > Manage installation > Move, then pick a folder on {drive}.",
    "Epic": "In the Epic Games Launcher: uninstall the game, then install it again and choose a folder on {drive}.",
    "EA": "In the EA app: Settings > Download > set the install location to {drive}, then reinstall the game.",
    "Ubisoft": "In Ubisoft Connect: uninstall the game, then install it again choosing a folder on {drive}.",
}


def game_advice(games: list[dict], drives: list[dict]) -> dict:
    target = _target_drive(drives, "games") or _target_drive(drives, "files")
    move, stale = [], []
    for g in games:
        path = g.get("install_path") or ""
        d = drive_for(path, drives)
        if target and d and d["root"] != target["root"]:
            how = GAME_STEPS.get(g.get("platform"), "Uninstall it from its launcher, then install it again on {drive}.")
            move.append({**g, "how": how.format(drive=target.get("label") or target["root"])})
        if g.get("is_stale"):
            stale.append(g)
    return {"games_drive": target["root"] if target else None, "to_move": move,
            "move_bytes": sum(g.get("size_bytes") or 0 for g in move),
            "not_played": stale, "not_played_bytes": sum(g.get("size_bytes") or 0 for g in stale)}


def suggest_roles(drives: list[dict], system_root: str, game_roots: Iterable[str] = ()) -> dict:
    """Default roles: system drive lean; a drive that already has games -> games; next biggest -> files."""
    roles = {}
    fixed = [d for d in drives if d.get("drive_type") not in ("Removable", "Network", "CD-ROM")]
    sysn = safety.normalize(system_root).rstrip("\\")
    others = []
    for d in fixed:
        if safety.normalize(d["root"]).rstrip("\\") == sysn:
            roles[d["root"]] = "system"
        else:
            others.append(d)
    game_counts = defaultdict(int)
    for g in game_roots:
        d = drive_for(g, others)
        if d:
            game_counts[d["root"]] += 1
    others.sort(key=lambda d: -(d.get("total") or 0))
    # games are big: with two or more spare drives, the one that already has games, else the biggest
    games_root = (max(game_counts, key=game_counts.get) if game_counts else others[0]["root"]) if len(others) >= 2 else None
    for d in others:
        if d["root"] == games_root and len(others) >= 2:
            roles[d["root"]] = "games"
        elif "files" not in roles.values():
            roles[d["root"]] = "files"
        else:
            roles[d["root"]] = "media" if "media" not in roles.values() and len(others) >= 3 else "files"
    for d in drives:
        roles.setdefault(d["root"], "untouched")
    return roles
