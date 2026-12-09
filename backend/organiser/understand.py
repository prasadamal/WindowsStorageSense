"""
Understanding what a file or a whole folder *is*, beyond its file type.

Plain rules, not guesses about the content of pictures:

* **TV episodes**: names with S01E02, 1x02 or "Season 2"; the show name is the
  part before the episode number.
* **Movies**: video files whose names carry a release year and/or release tags
  (1080p, BluRay, WEBRip, x265...). Phone clips ("VID_20240101") are not movies.
* **Game installers**: setup programs with game-installer signs (GOG
  "setup_..._(12345).exe", repack names, many .bin parts next to a setup.exe),
  as a file or as a whole folder.
* **Folders**: an album (mostly photos), a movie folder, a TV show, a music
  album, a course (lessons: numbered videos with notes), a game installer,
  mostly documents, or mixed.

A folder that holds an *installed* program anywhere inside it is never moved
(walk.py checks that); an installer folder is not an installed program.
"""

from __future__ import annotations

import os
import re
from typing import Optional

from .classify import VIDEO_EXTS

_EPISODE = re.compile(r"(?i)(?:^|[\s._\-\[(])(?:s(\d{1,2})[\s._-]?e(\d{1,3})|(\d{1,2})x(\d{2,3}))(?![\d])")
_SEASON = re.compile(r"(?i)\bseason[\s._-]*(\d{1,2})\b")
_YEAR = re.compile(r"(?:^|[\s._(\[])((?:19[3-9]|20[0-4])\d)(?:$|[\s._)\]])")
_RELEASE = re.compile(r"(?i)(?:^|[\s._\-\[(])(2160p|1080p|720p|480p|4k|uhd|hdr|bluray|blu-ray|brrip|bdrip|web-?dl|webrip|"
                      r"hdrip|dvdrip|hdtv|x264|x265|h\.?264|h\.?265|hevc|10bit|aac|dts|ddp?5\.1|yify|yts|rarbg|"
                      r"extended|remastered|imax|proper|repack)(?:$|[\s._\-\])])")
_FILM_YEAR = re.compile(r"\((?:19[3-9]|20[0-4])\d\)|[A-Za-z]\.(?:19[3-9]|20[0-4])\d(?:\.|$)")
_PHONE = re.compile(r"(?i)^(vid|img|pxl|mvimg|video|screen|rec|whatsapp|wa)[_\-\s]?\d")
_GOG_SETUP = re.compile(r"(?i)^setup_[\w.\- ]+?_\(?\d{3,}\)?[^\\/]*\.(exe|bin)$")
_REPACK = re.compile(r"(?i)(?:^|[^a-z0-9])(fitgirl|dodi|repack|elamigos|kaoskrew|gog[\s._-]?games|skidrow|"
                     r"tenoke|razor1911)(?:$|[^a-z0-9])")
SPLIT_PART = re.compile(r"(?i)\.(bin|part\d+\.rar|r\d{2}|\d{3})$|^(fg|setup)-.*\.bin$")


def tidy_title(stem: str) -> str:
    """'The.Movie.Name.2019.1080p' -> 'The Movie Name'."""
    cut = len(stem)
    for rx in (_YEAR, _RELEASE, _EPISODE, _SEASON):
        m = rx.search(stem)
        if m:
            cut = min(cut, m.start())
    title = re.sub(r"[._]+", " ", stem[:cut]).strip(" -[](")
    title = re.sub(r"\s+", " ", title)
    return title[:80] or stem[:80]


def episode_info(name: str) -> Optional[dict]:
    stem = os.path.splitext(name)[0]
    m = _EPISODE.search(stem)
    season = None
    if m:
        season = int(m.group(1) or m.group(3))
    else:
        s = _SEASON.search(stem)
        if not s:
            return None
        season = int(s.group(1))
    show = tidy_title(stem)
    if not show or show.lower().startswith(("episode", "season")):
        return None
    return {"show": show, "season": season}


def is_movie_name(name: str) -> bool:
    stem, ext = os.path.splitext(name)
    if ext.lower() not in VIDEO_EXTS or _PHONE.search(stem) or episode_info(name):
        return False
    # A year alone ("Goa 2023") is a holiday, not a film: films write it "(2014)" or "Name.2014."
    return bool(_RELEASE.search(stem)) or bool(_FILM_YEAR.search(stem)) and len(tidy_title(stem)) >= 2


def video_kind(name: str, size: int = 0) -> Optional[dict]:
    """{'kind': 'tv', 'show': ...} or {'kind': 'movies', 'title': ...} for a loose video file."""
    ep = episode_info(name)
    if ep:
        return {"kind": "tv", "show": ep["show"]}
    if is_movie_name(name) and size >= 200 * 1024 * 1024:
        return {"kind": "movies", "title": tidy_title(os.path.splitext(name)[0])}
    return None


def is_game_installer_file(name: str) -> bool:
    low = name.casefold()
    if _GOG_SETUP.search(low):
        return True
    return bool(_REPACK.search(low)) and low.endswith((".exe", ".iso", ".bin", ".rar", ".7z", ".zip"))


def folder_type(name: str, stats: dict) -> str:
    """One of: game_installer, tv, movie, album, music, course, documents, mixed.

    ``stats`` from walk._folder_stats: kinds (bytes per kind), count, video_names
    (sample), top_names (names directly inside), parts (count of .bin/.rNN parts),
    exe_top (setup-like programs directly inside)."""
    kinds = stats.get("kinds") or {}
    total = sum(kinds.values()) or 1
    share = {k: v / total for k, v in kinds.items()}
    top = [n.casefold() for n in stats.get("top_names", [])]
    low = name.casefold()

    setup_top = any(n in ("setup.exe", "install.exe", "installer.exe") or (n.startswith("setup") and n.endswith(".exe"))
                    for n in top)
    has_payload = setup_top or any(n.endswith((".iso", ".bin", ".esd")) for n in top)
    if (setup_top and (stats.get("parts", 0) >= 1 or any(n.endswith((".iso", ".esd")) for n in top)
                       or any(n in ("_redist", "redist", "_commonredist", "md5") for n in top))) \
            or (has_payload and _REPACK.search(low)) or any(is_game_installer_file(n) for n in top):
        return "game_installer"

    videos = stats.get("video_names", [])
    video_share = share.get("videos", 0)
    if video_share > 0.6:
        if _SEASON.search(low) or _EPISODE.search(low) or sum(1 for v in videos if episode_info(v)) >= 2:
            return "tv"
        lessons = sum(1 for v in videos if re.match(r"^\s*(\d{1,3}|lesson|lecture|module|part|chapter|day)\b", v, re.I))
        if re.search(r"(?i)course|tutorial|lecture|class|training|udemy|bootcamp|masterclass", low) or \
                (lessons >= 3 and lessons >= len(videos) / 2):
            return "course"
        if len(videos) <= 4 and (is_movie_name(name + ".mkv") or any(is_movie_name(v) for v in videos)):
            return "movie"
    if re.search(r"(?i)course|tutorial|lecture|udemy|bootcamp|masterclass", low) and video_share > 0.3:
        return "course"
    if share.get("photos", 0) + share.get("screenshots", 0) > 0.7:
        return "album"
    if share.get("music", 0) > 0.7:
        return "music"
    if share.get("documents", 0) + share.get("ebooks", 0) > 0.7:
        return "documents"
    return "mixed"


FOLDER_TYPE_LABELS = {
    "game_installer": "Game installer", "tv": "TV show", "movie": "Movie", "album": "Photo album",
    "music": "Music album", "course": "Course", "documents": "Documents", "mixed": "Folder", "private": "Private",
}

# Where each kind of folder goes (under My Files) and which drive job it wants.
FOLDER_PLACES = {
    "game_installer": ("Game installers", "games"),
    "tv": ("TV Shows", "media"),
    "movie": ("Movies", "media"),
    "album": ("Photos/Albums", "media"),
    "music": ("Music", "media"),
    "course": ("Courses", "files"),
    "documents": ("Documents", "files"),
    "private": ("Private", "files"),
}
