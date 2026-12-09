from datetime import datetime

import pytest

from content_search.query_parser import parse

NOW = datetime(2026, 12, 8, 15, 30)


def ts(*a):
    return datetime(*a).timestamp()


def chips(q):
    return {c["key"]: c["label"] for c in q.chips}


def test_rent_agreement_last_year():
    q = parse("rent agreement my landlord sent last year", NOW)
    assert q.terms == ["rent", "agreement", "landlord"]
    assert (q.date_from, q.date_to) == (ts(2025, 1, 1), ts(2026, 1, 1))
    assert chips(q) == {"date": "Last year (2025)"}
    assert "last year" not in q.text and "landlord" in q.text


def test_pdf_with_pan_number():
    q = parse("the PDF with my PAN number", NOW)
    assert q.exts == [".pdf"] and q.kinds == ["pdf"]
    assert q.terms == ["pan", "number"]
    assert "PDF" not in q.text


def test_photo_of_wifi_sticker():
    q = parse("photo of the Wi-Fi password sticker", NOW)
    assert q.kinds == ["image"]
    assert {"wi-fi", "password", "sticker"} <= set(q.terms)


@pytest.mark.parametrize("text,kind", [
    ("excel sheet of expenses", "spreadsheet"), ("my slides about hiring", "presentation"),
    ("powerpoint deck", "presentation"), ("videos of the wedding", "video"),
    ("screenshot of error", "image"), ("songs", "audio"), ("email from bank", "email"),
    ("word document resume", "word"), ("फोटो", "image"), ("ഫോട്ടോ", "image"),
])
def test_type_words(text, kind):
    assert parse(text, NOW).kinds == [kind]


def test_screenshot_word_stays_searchable():
    q = parse("screenshot of error", NOW)
    assert "screenshot" in q.terms and "error" in q.terms


def test_two_kinds():
    q = parse("pdf or word file about visa", NOW)
    assert q.kinds == ["word", "pdf"] or q.kinds == ["pdf", "word"]
    assert ".pdf" in q.exts and ".docx" in q.exts


@pytest.mark.parametrize("text,start,end,label", [
    ("bills today", (2026, 12, 8), (2026, 12, 9), "Today"),
    ("bills yesterday", (2026, 12, 7), (2026, 12, 8), "Yesterday"),
    ("bills last week", (2026, 11, 30), (2026, 12, 7), "Last week"),
    ("bills this week", (2026, 12, 7), None, "This week"),
    ("bills last month", (2026, 11, 1), (2026, 12, 1), "Last month"),
    ("bills this month", (2026, 12, 1), None, "This month"),
    ("bills this year", (2026, 1, 1), None, "This year (2026)"),
    ("bills in March", (2026, 3, 1), (2026, 4, 1), "March 2026"),
    ("bills in December", (2026, 12, 1), (2027, 1, 1), "December 2026"),
    ("receipts from 2024", (2024, 1, 1), (2025, 1, 1), "2024"),
    ("salary slip march 2024", (2024, 3, 1), (2024, 4, 1), "March 2024"),
    ("photos from last 10 days", (2026, 11, 28), None, "Last 10 days"),
    ("recent invoices", (2026, 11, 8), None, "Last 30 days"),
])
def test_dates(text, start, end, label):
    q = parse(text, NOW)
    assert q.date_from == ts(*start)
    assert q.date_to == (ts(*end) if end else None)
    assert chips(q)["date"] == label


def test_bare_month_in_future_means_last_year():
    q = parse("trip photos in August", datetime(2026, 3, 2))
    assert q.date_from == ts(2025, 8, 1)


def test_month_and_year_stay_as_search_words():
    q = parse("salary slip march 2024", NOW)
    assert {"march", "2024", "salary", "slip"} <= set(q.terms)
    assert "march 2024" in q.text.lower()


def test_may_is_not_a_month_without_context():
    q = parse("you may need this form", NOW)
    assert q.date_from is None


def test_folder_words():
    q = parse("invoice in Downloads", NOW)
    assert q.folder == "Downloads" and chips(q)["folder"] == "In Downloads"
    assert q.terms == ["invoice"]
    q = parse("tax papers from my desktop folder", NOW)
    assert q.folder == "Desktop"
    q = parse("report in Projects", NOW, extra_folders=[r"D:\Work\Projects"])
    assert q.folder == "Projects"


@pytest.mark.parametrize("text,min_size,max_size", [
    ("big videos", 25 * 1024 ** 2, None), ("huge files", 500 * 1024 ** 2, None),
    ("pdf over 5 mb", 5 * 1024 ** 2, None), ("photos larger than 1.5 GB", int(1.5 * 1024 ** 3), None),
    ("notes under 100 kb", None, 100 * 1024),
])
def test_size(text, min_size, max_size):
    q = parse(text, NOW)
    assert (q.min_size, q.max_size) == (min_size, max_size)
    assert "size" in chips(q)


def test_ignored_chips_drop_filters_but_keep_working():
    q = parse("big pdf in Downloads last year", NOW, ignore=["kind:pdf", "date", "folder", "size"])
    assert not q.has_filters and q.chips == []


def test_everything_together():
    q = parse("big screenshots in Downloads from last week", NOW)
    assert set(chips(q)) == {"kind:image", "folder", "date", "size"}
    assert q.terms == ["screenshots"]


def test_indic_queries_keep_whole_words():
    assert parse("किराया समझौता", NOW).terms == ["किराया", "समझौता"]
    assert parse("വാടക കരാർ", NOW).terms == ["വാടക", "കരാർ"]


def test_stopwords_only_and_empty():
    q = parse("the my of", NOW)
    assert q.terms == [] and not q.chips
    assert parse("   ", NOW).terms == []


def test_odd_characters_do_not_crash():
    for text in ['"quoted" AND (stuff)', "C:\\Users\\x", "a*b?c", "50% off", "email@example.com", "🙂"]:
        parse(text, NOW)
    assert "email@example.com" in parse("email@example.com", NOW).terms


def test_synonyms_are_extra_terms_only():
    q = parse("payslip from march", NOW)
    assert "payslip" in q.terms
    assert {"salary", "slip"} <= set(q.extra_terms)
    assert "salary" not in q.terms
    assert "lease" in parse("rent agreement", NOW).extra_terms
