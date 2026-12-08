import os

import pytest

from content_search import provenance as pv

NOTE = ("[ZoneTransfer]\r\nZoneId=3\r\nReferrerUrl=https://mail.google.com/\r\n"
        "HostUrl=https://mail-attachment.googleusercontent.com/attachment/u/0/?x=1\r\n")


def test_parse_zone_identifier():
    p = pv.parse_zone_identifier(NOTE)
    assert p.zone == 3 and p.host == "mail-attachment.googleusercontent.com"
    assert pv.parse_zone_identifier("hello") is None
    p2 = pv.parse_zone_identifier("[ZoneTransfer]\nZoneId=3\nHostUrl=about:internet\nReferrerUrl=https://www.irctc.co.in/x")
    assert p2.host == "irctc.co.in"           # falls back to the referrer; about: is ignored


@pytest.mark.parametrize("host,label", [
    ("mail-attachment.googleusercontent.com", "Gmail"), ("web.whatsapp.com", "WhatsApp"),
    ("media-bom.whatsapp.net", "WhatsApp"), ("netbanking.hdfcbank.com", "HDFC Bank"),
    ("objects.githubusercontent.com", "GitHub"), ("example.org", "example.org"), ("", "Unknown"),
    ("notmicrosoft.com", "notmicrosoft.com"),
])
def test_friendly_labels(host, label):
    assert pv.label_for(host) == label


def test_grouping_by_source_with_unknowns():
    notes = {"/a.pdf": pv.parse_zone_identifier(NOTE),
             "/b.pdf": pv.parse_zone_identifier(NOTE.replace("mail-attachment.googleusercontent.com", "mail.google.com")),
             "/c.exe": pv.parse_zone_identifier("[ZoneTransfer]\nZoneId=3\nHostUrl=https://sketchy.example/dl"),
             "/d.txt": None}
    files = [{"path": p, "name": p[1:], "size": s, "mtime": m}
             for p, s, m in (("/a.pdf", 100, 1), ("/b.pdf", 50, 2), ("/c.exe", 900, 3), ("/d.txt", 5, 4))]
    r = pv.group_by_source(files, reader=notes.get)
    assert [g["source"] for g in r["groups"]] == ["sketchy.example", "Gmail"]
    gmail = r["groups"][1]
    assert gmail["count"] == 2 and gmail["bytes"] == 150 and [f["name"] for f in gmail["files"]] == ["b.pdf", "a.pdf"]
    assert r["unknown"] == 1 and r["scanned"] == 4


@pytest.mark.skipif(os.name != "nt", reason="NTFS alternate data streams exist only on Windows")
def test_reads_real_zone_identifier_without_changing_the_file(tmp_path):
    f = tmp_path / "bill.pdf"
    f.write_bytes(b"%PDF")
    with open(str(f) + ":Zone.Identifier", "w") as s:
        s.write(NOTE)
    before = (f.read_bytes(), f.stat().st_mtime_ns)
    assert pv.read_zone_identifier(str(f)).host == "mail-attachment.googleusercontent.com"
    assert (f.read_bytes(), f.stat().st_mtime_ns) == before
    assert pv.read_zone_identifier(str(tmp_path / "missing.pdf")) is None


def test_reader_is_a_noop_off_windows(tmp_path):
    if os.name != "nt":
        f = tmp_path / "x"
        f.write_bytes(b"x")
        assert pv.read_zone_identifier(str(f)) is None
