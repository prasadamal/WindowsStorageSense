import sys
import zipfile

import pytest

from content_fixtures import make_docx, make_eml, make_pdf, make_pptx, make_rtf, make_xlsx
from content_search import extractors as ex
from content_search import ocr


def texts(result):
    return "\n".join(s.text for s in result.segments)


def test_plain_text_utf8_and_legacy_encodings(tmp_path):
    (tmp_path / "a.txt").write_text("Rent agreement for the Kochi flat", encoding="utf-8")
    (tmp_path / "b.md").write_bytes("# Notes\nCafé crème — résumé".encode("cp1252"))
    (tmp_path / "c.csv").write_bytes("﻿name,amount\nRent,15000".encode("utf-8"))
    (tmp_path / "d.txt").write_bytes("किराया समझौता".encode("utf-16"))
    assert "Kochi" in texts(ex.extract(str(tmp_path / "a.txt")))
    assert "résumé" in texts(ex.extract(str(tmp_path / "b.md")))
    csv = texts(ex.extract(str(tmp_path / "c.csv")))
    assert csv.startswith("name,amount") and "15000" in csv
    assert "किराया" in texts(ex.extract(str(tmp_path / "d.txt")))


def test_binary_file_with_text_extension_is_name_only(tmp_path):
    p = tmp_path / "weird.txt"
    p.write_bytes(b"\x00\x01\x02binary" * 100)
    assert ex.extract(str(p)).status == "name_only"


def test_docx_paragraphs_and_header(tmp_path):
    p = make_docx(tmp_path / "lease.docx", ["Rental agreement", "Monthly rent: Rs 15,000"], header="Page header text")
    r = ex.extract(str(p))
    assert r.status == "ok"
    assert "Monthly rent" in texts(r) and "Page header text" in texts(r)


def test_xlsx_sheets_shared_strings_and_numbers(tmp_path):
    p = make_xlsx(tmp_path / "budget.xlsx", {"Expenses": [["Item", "Amount"], ["Rent", 15000]],
                                             "Income": [["Salary", 51200]]})
    r = ex.extract(str(p))
    labels = [s.label for s in r.segments]
    assert labels == ["Expenses", "Income"]
    assert "Rent\t15000" in r.segments[0].text and "51200" in r.segments[1].text
    assert r.segments[1].page == 2


def test_pptx_slides_keep_numbers_and_notes(tmp_path):
    p = make_pptx(tmp_path / "deck.pptx", ["Quarterly results", "Hiring plan"], notes={2: "Speaker note about interns"})
    r = ex.extract(str(p))
    assert [s.page for s in r.segments] == [1, 2]
    assert r.segments[1].label == "Slide 2" and "interns" in r.segments[1].text


def test_pdf_text_with_page_numbers(tmp_path):
    p = make_pdf(tmp_path / "pan.pdf", ["Cover page of the file", "", "PAN: ABCDE1234F Income Tax Department"])
    r = ex.extract(str(p))
    assert r.status == "ok"
    pages = {s.page: s.text for s in r.segments}
    assert "ABCDE1234F" in pages[3] and 2 not in pages


def test_scanned_pdf_without_ocr_says_so(tmp_path):
    p = make_pdf(tmp_path / "scan.pdf", ["", ""])
    r = ex.extract(str(p))
    assert r.status == "ocr_off" and "OCR" in r.note


def test_scanned_pdf_uses_ocr_callable(tmp_path):
    p = make_pdf(tmp_path / "scan.pdf", ["", "Typed text that is long enough to be real"])
    seen = []

    def fake_ocr(image):
        seen.append(image.size)
        return "Wi-Fi password sunflower2024"

    r = ex.extract(str(p), ocr=fake_ocr)
    assert r.ocr_used and len(seen) == 1
    assert {s.page: s.text for s in r.segments}[1] == "Wi-Fi password sunflower2024"


def test_image_needs_ocr(tmp_path):
    from PIL import Image
    p = tmp_path / "sticker.png"
    Image.new("RGB", (40, 20), "white").save(p)
    assert ex.extract(str(p)).status == "ocr_off"
    r = ex.extract(str(p), ocr=lambda im: "HomeNet password sunflower")
    assert r.ocr_used and "sunflower" in texts(r)


def test_html_drops_scripts_and_keeps_title(tmp_path):
    p = tmp_path / "page.html"
    p.write_text("<html><head><title>Bill</title><script>var secret=1</script></head>"
                 "<body><p>Electricity bill &amp; due date</p></body></html>")
    t = texts(ex.extract(str(p)))
    assert t.startswith("Bill") and "Electricity bill & due date" in t and "secret" not in t


def test_eml_headers_body_and_attachment_names(tmp_path):
    p = make_eml(tmp_path / "mail.eml", "Rent agreement", "Please find the signed agreement attached.",
                 html="<p>HTML copy</p>", attachment="agreement.pdf")
    r = ex.extract(str(p))
    t = texts(r)
    assert "Subject: Rent agreement" in t and "signed agreement" in t and "agreement.pdf" in t
    assert "HTML copy" not in t  # plain part preferred


def test_rtf_text_without_control_words_or_info(tmp_path):
    p = make_rtf(tmp_path / "letter.rtf", "Dear tenant,\nThe rent is due {soon}.")
    t = texts(ex.extract(str(p)))
    assert "Dear tenant" in t and "{soon}" in t and "Secret title" not in t and "rtf1" not in t


def test_rtf_unicode_escapes():
    assert ex.rtf_to_text(r"{\rtf1 Caf\u233?, \'e9t\'e9}") == "Café, été"


def test_damaged_files_never_raise(tmp_path):
    for name in ("bad.docx", "bad.xlsx", "bad.pptx", "bad.pdf"):
        (tmp_path / name).write_bytes(b"this is not what it claims to be")
        r = ex.extract(str(tmp_path / name))
        assert r.status == "error" and r.note


def test_zip_bomb_member_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "MAX_XML_BYTES", 1000)
    p = make_docx(tmp_path / "big.docx", ["x" * 5000])
    r = ex.extract(str(p))
    assert r.status == "error" and "too large" in r.note


def test_dtd_in_office_xml_is_refused(tmp_path):
    p = tmp_path / "evil.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
    assert ex.extract(str(p)).status == "error"


def test_timeout_is_reported(tmp_path, monkeypatch):
    p = make_pdf(tmp_path / "slow.pdf", ["one", "two"])
    r = ex.extract(str(p), timeout=-1)
    assert r.status == "timeout"


def test_unknown_types_are_name_only(tmp_path):
    p = tmp_path / "movie.mkv"
    p.write_bytes(b"\x1a\x45\xdf\xa3")
    assert ex.extract(str(p)).status == "name_only"


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows message")
def test_ocr_reports_unavailable_off_windows():
    st = ocr.status()
    assert st["available"] is False and "Windows" in st["reason"]
    assert ocr.get_ocr(True) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OCR only exists on Windows")
def test_windows_ocr_status_is_reported():
    # On CI the runner may have no OCR language pack; either way status must explain itself.
    st = ocr.status()
    assert isinstance(st["available"], bool)
    assert st["available"] or st["reason"]
    if st["available"]:
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (600, 120), "white")
        ImageDraw.Draw(im).text((10, 40), "HELLO OCR 2024", fill="black")
        assert isinstance(ocr.recognize(im.resize((1800, 360))), str)
