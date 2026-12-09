"""
Where did this file come from?

When a browser, Outlook or a chat app saves a file, Windows attaches a small
hidden note to it (an NTFS "Zone.Identifier" stream) with the page it was
downloaded from. This module reads that note (read-only) and groups files by
source: WhatsApp, Gmail, your bank, an installer site...

Pure parsing and grouping live here and are tested everywhere; only
``read_zone_identifier`` touches Windows.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Optional
from urllib.parse import urlparse

ZONES = {0: "This PC", 1: "Local network", 2: "Trusted site", 3: "Internet", 4: "Restricted site"}

# host suffix -> friendly label. First match wins (most specific first).
KNOWN_SOURCES: tuple[tuple[str, str], ...] = (
    ("web.whatsapp.com", "WhatsApp"), ("whatsapp.net", "WhatsApp"), ("whatsapp.com", "WhatsApp"),
    ("mail.google.com", "Gmail"), ("mail-attachment.googleusercontent.com", "Gmail"),
    ("outlook.live.com", "Outlook"), ("outlook.office.com", "Outlook"), ("outlook.office365.com", "Outlook"),
    ("drive.google.com", "Google Drive"), ("docs.google.com", "Google Drive"), ("drive.usercontent.google.com", "Google Drive"),
    ("onedrive.live.com", "OneDrive"), ("1drv.ms", "OneDrive"), ("sharepoint.com", "SharePoint"),
    ("dropbox.com", "Dropbox"), ("telegram.org", "Telegram"), ("t.me", "Telegram"),
    ("discord.com", "Discord"), ("discordapp.com", "Discord"), ("slack.com", "Slack"),
    ("teams.microsoft.com", "Microsoft Teams"), ("zoom.us", "Zoom"),
    ("irctc.co.in", "IRCTC"), ("makemytrip.com", "MakeMyTrip"), ("goibibo.com", "Goibibo"),
    ("incometax.gov.in", "Income Tax portal"), ("uidai.gov.in", "Aadhaar (UIDAI)"),
    ("digilocker.gov.in", "DigiLocker"), ("gst.gov.in", "GST portal"), ("epfindia.gov.in", "EPFO"),
    ("hdfcbank.com", "HDFC Bank"), ("icicibank.com", "ICICI Bank"), ("onlinesbi.sbi", "SBI"),
    ("sbi.co.in", "SBI"), ("axisbank.com", "Axis Bank"), ("kotak.com", "Kotak"),
    ("github.com", "GitHub"), ("githubusercontent.com", "GitHub"), ("sourceforge.net", "SourceForge"),
    ("microsoft.com", "Microsoft"), ("apple.com", "Apple"), ("mozilla.org", "Mozilla"),
    ("youtube.com", "YouTube"), ("instagram.com", "Instagram"), ("facebook.com", "Facebook"),
    ("amazon.in", "Amazon"), ("amazon.com", "Amazon"), ("flipkart.com", "Flipkart"),
    ("swiggy.com", "Swiggy"), ("zomato.com", "Zomato"), ("paytm.com", "Paytm"),
    ("wetransfer.com", "WeTransfer"), ("we.tl", "WeTransfer"),
)


@dataclass(frozen=True)
class Provenance:
    zone: Optional[int]
    host_url: str = ""
    referrer_url: str = ""

    @property
    def host(self) -> str:
        for url in (self.host_url, self.referrer_url):
            h = host_of(url)
            if h:
                return h
        return ""


def parse_zone_identifier(text: str) -> Optional[Provenance]:
    """Parse the text of a Zone.Identifier stream. None if it is not one."""
    if "[ZoneTransfer]" not in text:
        return None
    values: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            values[k.strip().lower()] = v.strip()
    zone = values.get("zoneid")
    return Provenance(
        int(zone) if zone and zone.isdigit() else None,
        values.get("hosturl", ""), values.get("referrerurl", ""))


def host_of(url: str) -> str:
    if not url or url.lower().startswith(("about:", "file:", "data:")):
        return ""
    try:
        h = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def label_for(host: str) -> str:
    """A friendly source name for a host, e.g. mail-attachment.googleusercontent.com -> Gmail."""
    for suffix, label in KNOWN_SOURCES:
        if host == suffix or host.endswith("." + suffix):
            return label
    return host or "Unknown"


def read_zone_identifier(path: str) -> Optional[Provenance]:
    """Windows only: read the hidden download note of *path* (never modifies it)."""
    if os.name != "nt":
        return None
    try:
        with open(path + ":Zone.Identifier", "r", encoding="utf-8", errors="replace") as f:
            return parse_zone_identifier(f.read(8192))
    except OSError:
        return None


def group_by_source(files: Iterable[dict], reader: Callable[[str], Optional[Provenance]] = read_zone_identifier,
                    per_group: int = 50) -> dict:
    """``files``: dicts with path, name, size, mtime. Returns groups sorted by size, biggest first."""
    groups: dict[str, dict] = {}
    unknown = 0
    for f in files:
        p = reader(f["path"])
        if p is None or not p.host:
            unknown += 1
            continue
        label = label_for(p.host)
        g = groups.setdefault(label, {"source": label, "hosts": set(), "count": 0, "bytes": 0, "files": []})
        g["hosts"].add(p.host)
        g["count"] += 1
        g["bytes"] += f["size"]
        if len(g["files"]) < per_group:
            g["files"].append({"path": f["path"], "name": f["name"], "size": f["size"], "mtime": f["mtime"],
                               "host": p.host, "from": p.host_url or p.referrer_url,
                               "zone": ZONES.get(p.zone, "Unknown")})
    out = sorted(groups.values(), key=lambda g: -g["bytes"])
    for g in out:
        g["hosts"] = sorted(g["hosts"])
        g["files"].sort(key=lambda x: -x["mtime"])
    return {"groups": out, "unknown": unknown, "scanned": unknown + sum(g["count"] for g in out)}
