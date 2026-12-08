import os
import time
from datetime import datetime
from pathlib import Path

import pytest

from content_fixtures import make_docx, make_pdf, make_xlsx
from content_search import chunking, embedder, rules
from content_search.indexer import SearchService
from content_search.ranking import Hit, fuse, keep_meaningful, name_match_fraction, recency_boost
from content_search.search import build_snippet, fast_name_search, fts_query, run_query
from content_search.store import FTS_TOKENIZE
from helpers import age, write


@pytest.fixture(autouse=True)
def stub_embedder(monkeypatch):
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    embedder.reset_cache()
    yield
    embedder.reset_cache()


@pytest.fixture
def svc(fake_windows, root):
    s = SearchService(root / "_idx" / "content_index.db")
    s.update_settings({"throttle_ms": 0, "pause_on_battery_saver": False})
    yield s
    s.cancel()
    s.wait(10)
    s.store.close_all()


def index(svc, folders=None, **kw):
    if folders is not None:
        res = svc.set_folders([str(f) for f in folders])
        assert not res["refused"], res
    assert svc.start(**kw)["started"]
    svc.wait(60)
    assert svc.state["state"] == "done", svc.state
    return svc.state


def paths(result):
    return [Path(r["path"]).name for r in result["results"]]


# ---------------------------------------------------------------------------
# Rules: what may be indexed
# ---------------------------------------------------------------------------

def test_secret_files_are_recognised():
    for name in (".env", ".env.local", "prod.env", "server.pem", "my.key", "cert.pfx", "id_rsa",
                 "id_ed25519.pub", "vault.kdbx", "wallet.dat", ".npmrc", "credentials.json", "client.ovpn"):
        assert rules.is_secret_file(name), name
    for name in ("rent.pdf", "keynote.pptx", "environment.docx", "monkey.jpg", "notes.txt"):
        assert not rules.is_secret_file(name), name


def test_root_problem_refuses_system_appdata_and_broad_roots(fake_windows):
    fw = fake_windows
    assert rules.root_problem(str(fw.windir)) == "system or program folder"
    assert rules.root_problem(str(fw.program_files / "App")) == "system or program folder"
    assert rules.root_problem(str(fw.appdata / "Code")) == "application data folder"
    assert rules.root_problem(str(fw.programdata)) == "application data folder"
    assert "too broad" in rules.root_problem(str(fw.home))
    assert rules.root_problem(str(fw.documents / "node_modules")) is not None
    assert rules.root_problem("relative\\path") == "not an absolute path"
    assert rules.root_problem(str(fw.documents)) is None


@pytest.fixture
def no_registry(monkeypatch):
    # The real PC's "User Shell Folders" registry key must not leak into tests.
    monkeypatch.setattr(rules, "_shell_folders", lambda: {})


def test_default_folders_are_the_libraries(fake_windows, no_registry):
    found = [Path(p).name for p in rules.default_folders()]
    assert found == ["Documents", "Desktop", "Downloads", "Pictures"]


def test_default_folders_follow_onedrive(fake_windows, monkeypatch, no_registry):
    od = fake_windows.home / "OneDrive"
    (od / "Documents").mkdir(parents=True)
    monkeypatch.setenv("OneDrive", str(od))
    assert rules.default_folders()[0] == str(od / "Documents")


def test_default_folders_prefer_where_windows_says(fake_windows, monkeypatch):
    moved = fake_windows.c / "D" / "MyDocs"
    moved.mkdir(parents=True)
    monkeypatch.setattr(rules, "_shell_folders", lambda: {"Documents": str(moved)})
    assert rules.default_folders()[0] == str(moved)


def test_indexer_skips_secrets_hidden_package_and_excluded(svc, fake_windows):
    d = fake_windows.documents
    write(d / "rent.txt", "rent agreement with landlord")
    write(d / ".env", "API_KEY=supersecret")
    write(d / "deploy" / "server.pem", "-----BEGIN PRIVATE KEY-----")
    write(d / "proj" / "node_modules" / "lib" / "readme.txt", "rent rent rent")
    write(d / "proj" / ".git" / "config", "rent")
    write(d / "proj" / "venv" / "notes.txt", "rent")
    write(d / "Private" / "diary.txt", "rent paid")
    write(d / "Chrome" / "User Data" / "Default" / "History.txt", "rent site")
    svc.update_settings({"excluded": [str(d / "Private")]})
    index(svc, [d])
    indexed = {Path(r[0]).name for r in svc.store.conn.execute("SELECT path FROM files")}
    assert indexed == {"rent.txt"}
    text = " ".join(r[0] for r in svc.store.conn.execute("SELECT text FROM chunks"))
    assert "supersecret" not in text and "PRIVATE KEY" not in text


def test_set_folders_refuses_protected_and_missing(svc, fake_windows):
    res = svc.set_folders([str(fake_windows.windir), str(fake_windows.documents),
                           str(fake_windows.documents / "nope"), str(fake_windows.local)])
    assert res["folders"] == [str(fake_windows.documents)]
    assert {r["reason"] for r in res["refused"]} == {"system or program folder", "folder not found",
                                                     "application data folder"}


def test_indexing_never_modifies_user_files(svc, fake_windows):
    d = fake_windows.documents
    files = [write(d / "a.txt", "hello world"), make_pdf(d / "b.pdf", ["pdf text here"]),
             make_docx(d / "c.docx", ["docx text"])]
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}
    index(svc, [d])
    assert {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files} == before


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def test_chunks_respect_size_and_overlap():
    para = "The tenant shall pay the monthly rent on the fifth day of every month. "
    text = "\n\n".join(para * 6 for _ in range(20))
    chunks = chunking.chunk_segment(text, page=3, label=None)
    assert len(chunks) > 5
    for c in chunks:
        assert chunking.estimate_tokens(c.text) <= chunking.MAX_TOKENS
        assert c.page == 3
        assert text[c.start:c.end].strip() == c.text
    assert chunks[1].start < chunks[0].end  # overlap


def test_chunk_hard_splits_text_without_sentences():
    text = "word " * 5000
    chunks = chunking.chunk_segment(text)
    assert all(chunking.estimate_tokens(c.text) <= chunking.MAX_TOKENS for c in chunks)


def test_chunks_indic_text_by_density():
    ml = "ഈ വാടക കരാർ വീട്ടുടമസ്ഥനും വാടകക്കാരനും തമ്മിലുള്ളതാണ്. " * 80
    chunks = chunking.chunk_segment(ml)
    assert len(chunks) >= 3
    assert all(len(c.text) < 1400 for c in chunks)


def test_short_text_is_one_chunk_and_segments_keep_order():
    from content_search.extractors import Segment
    out = chunking.chunk_segments([Segment("first page", 1), Segment("second page", 2)])
    assert [(c.text, c.page, c.ordinal) for c in out] == [("first page", 1, 0), ("second page", 2, 1)]


# ---------------------------------------------------------------------------
# Incremental indexing
# ---------------------------------------------------------------------------

def test_incremental_reindex_only_changed_files(svc, fake_windows):
    d = fake_windows.documents
    a = write(d / "a.txt", "alpha original text")
    b = write(d / "b.txt", "bravo text")
    c = write(d / "c.txt", "charlie text")
    st = index(svc, [d])
    assert st["added"] == 3

    st = index(svc)
    assert (st["added"], st["updated"], st["unchanged"], st["removed"]) == (0, 0, 3, 0)

    write(a, "alpha changed text with new words")
    b_mtime = b.stat().st_mtime
    os.utime(b, (b_mtime + 50, b_mtime + 50))      # touched, same content
    c.unlink()
    write(d / "d.txt", "delta text")
    st = index(svc)
    assert (st["added"], st["updated"], st["unchanged"], st["removed"]) == (1, 1, 1, 1)
    assert paths(run_query(svc, "changed")) == ["a.txt"]
    assert run_query(svc, "charlie")["results"] == []


def test_removing_a_folder_forgets_its_files(svc, fake_windows):
    write(fake_windows.documents / "doc.txt", "quarterly report")
    write(fake_windows.downloads / "dl.txt", "quarterly invoice")
    index(svc, [fake_windows.documents, fake_windows.downloads])
    assert len(run_query(svc, "quarterly")["results"]) == 2
    svc.set_folders([str(fake_windows.documents)])
    assert paths(run_query(svc, "quarterly")) == ["doc.txt"]


def test_turning_ocr_on_retries_scans(svc, fake_windows, monkeypatch):
    from content_search import ocr as ocr_mod
    make_pdf(fake_windows.documents / "scan.pdf", [""])
    index(svc, [fake_windows.documents])
    row = svc.store.file_row(str(fake_windows.documents / "scan.pdf"))
    assert row["status"] == "ocr_off"
    monkeypatch.setattr(ocr_mod, "get_ocr", lambda enabled: (lambda im: "wifi password sunflower") if enabled else None)
    svc.update_settings({"ocr_enabled": True})
    st = index(svc)
    assert st["updated"] == 1
    assert paths(run_query(svc, "sunflower")) == ["scan.pdf"]


def test_files_over_size_limit_are_found_by_name_only(svc, fake_windows):
    write(fake_windows.documents / "electricity-notes.txt", "secret contents " * 100_000)
    svc.update_settings({"max_file_mb": 1})
    index(svc, [fake_windows.documents])
    row = svc.store.file_row(str(fake_windows.documents / "electricity-notes.txt"))
    assert row["status"] == "too_big" and row["chunks"] == 0
    assert paths(run_query(svc, "electricity notes")) == ["electricity-notes.txt"]
    assert run_query(svc, "contents")["results"] == []


def test_a_crashing_extractor_does_not_stop_the_run(svc, fake_windows, monkeypatch):
    from content_search import extractors
    write(fake_windows.documents / "a.txt", "fine text one")
    write(fake_windows.documents / "b.txt", "fine text two")
    real = extractors.extract

    def flaky(path, **kw):
        if path.endswith("a.txt"):
            raise RuntimeError("boom")
        return real(path, **kw)

    monkeypatch.setattr(extractors, "extract", flaky)
    st = index(svc, [fake_windows.documents])
    assert st["failed"] == 1
    assert paths(run_query(svc, "two")) == ["b.txt"]


def test_pause_resume_and_cancel(svc, fake_windows, monkeypatch):
    for i in range(30):
        write(fake_windows.documents / f"f{i}.txt", f"file number {i}")
    svc.update_settings({"throttle_ms": 20})
    svc.set_folders([str(fake_windows.documents)])
    svc.start()
    time.sleep(0.15)
    svc.pause()
    time.sleep(0.1)
    done = svc.state["done"]
    time.sleep(0.3)
    assert svc.state["state"] == "paused" and svc.state["done"] == done
    svc.resume()
    time.sleep(0.1)
    svc.cancel()
    svc.wait(10)
    assert svc.state["state"] == "cancelled"
    assert svc.state["done"] < 30


def test_cancelled_run_does_not_forget_files(svc, fake_windows):
    for i in range(5):
        write(fake_windows.documents / f"f{i}.txt", f"keep me {i}")
    index(svc, [fake_windows.documents])
    svc.update_settings({"throttle_ms": 50})
    svc.start(full=True)
    time.sleep(0.05)
    svc.cancel()
    svc.wait(10)
    assert svc.store.stats()["files"] == 5


def test_wipe_deletes_the_index_file(svc, fake_windows):
    write(fake_windows.documents / "a.txt", "something")
    index(svc, [fake_windows.documents])
    run_query(svc, "something")
    svc.wipe()
    assert svc.store.stats()["files"] == 0
    assert svc.settings()["enabled"] is False
    assert svc.settings()["folders"] == [str(fake_windows.documents)]


# ---------------------------------------------------------------------------
# Searching
# ---------------------------------------------------------------------------

@pytest.fixture
def library(svc, fake_windows):
    d, dl = fake_windows.documents, fake_windows.downloads
    make_pdf(d / "Lease 2025.pdf", ["Residential lease. The landlord Mr Joseph lets the flat in Kochi.",
                                    "Monthly rent Rs 15,000 payable on the fifth."])
    make_docx(d / "letter.docx", ["Dear Sir, my PAN number is ABCDE1234F for the tax filing."])
    make_xlsx(d / "budget.xlsx", {"2024": [["Rent", 15000], ["Groceries", 8000]]})
    write(d / "notes" / "wifi.txt", "Router HomeNet password sunflower2024")
    write(d / "hindi.txt", "यह किरायानामा मकान मालिक और किरायेदार के बीच है")
    write(d / "malayalam.txt", "ഈ വാടക കരാർ വീട്ടുടമസ്ഥനും വാടകക്കാരനും തമ്മിലുള്ളതാണ്")
    write(dl / "Screenshot 2026-01-04.png", b"\x89PNG not really")
    write(dl / "big-movie.mkv", b"\x00" * (30 * 1024 * 1024))
    age(d / "budget.xlsx", 400)
    age(d / "Lease 2025.pdf", 5)
    index(svc, [d, dl])
    return svc


def test_keyword_search_finds_pdf_page(library):
    r = run_query(library, "monthly rent")
    top = r["results"][0]
    assert top["name"] == "Lease 2025.pdf" and top["page"] == 2
    assert "words" in top["matched_by"]
    assert any(p["hit"] and p["text"].lower() == "rent" for p in top["snippet"])
    assert "rent" in top["why"]


def test_kind_filter_and_chip(library):
    r = run_query(library, "the PDF with my PAN number")
    assert {c["key"] for c in r["query"]["chips"]} == {"kind:pdf"}
    assert all(x["ext"] == ".pdf" for x in r["results"])
    r2 = run_query(library, "the PDF with my PAN number", ignore=["kind:pdf"])
    assert r2["results"][0]["name"] == "letter.docx"


def test_indic_words_are_searchable(library):
    assert paths(run_query(library, "किरायानामा"))[0] == "hindi.txt"
    assert paths(run_query(library, "വാടക കരാർ"))[0] == "malayalam.txt"


def test_prefix_and_partial_words(library):
    assert "budget.xlsx" in paths(run_query(library, "groceries"))
    assert paths(run_query(library, "sunflower"))[0] == "wifi.txt"


def test_filename_matches_without_content(library):
    r = run_query(library, "screenshot")
    assert r["results"][0]["name"].startswith("Screenshot")
    assert "name" in r["results"][0]["matched_by"]


def test_filters_only_query_lists_files(library):
    r = run_query(library, "big videos in Downloads")
    assert paths(r) == ["big-movie.mkv"]
    assert {c["type"] for c in r["query"]["chips"]} == {"kind", "folder", "size"}


def test_date_filter(library):
    now = datetime.now()
    r = run_query(library, f"rent in {now.year - 1}", now=now)
    names = paths(r)
    assert "budget.xlsx" in names and "Lease 2025.pdf" not in names


def test_fts_query_is_injection_safe(library):
    for q in ['rent" OR "x', "NEAR(rent pay)", "rent*", "-rent", "a AND", "^"]:
        run_query(library, q)  # must not raise
    assert fts_query(['he"llo', "ab"]) == '"hello"* OR "ab"'


def test_deleted_file_disappears_from_results(library, fake_windows):
    (fake_windows.documents / "notes" / "wifi.txt").unlink()
    assert run_query(library, "sunflower")["results"] == []


def test_meaning_results_come_from_vectors(library):
    # With the stub embedder, shared character trigrams stand in for meaning.
    r = run_query(library, "lease landlord", mode="meaning")
    assert r["results"] and r["results"][0]["name"] == "Lease 2025.pdf"
    assert r["results"][0]["matched_by"] == ["meaning", "name"]


def test_explorer_fast_path(library, fake_windows):
    hits = fast_name_search(library, str(fake_windows.documents), "lease", 50)
    assert [Path(p).name for p in hits] == ["Lease 2025.pdf"]
    assert fast_name_search(library, str(fake_windows.pictures), "lease", 50) is None
    assert fast_name_search(library, str(fake_windows.documents / "notes"), "wifi", 50) == \
        [str(fake_windows.documents / "notes" / "wifi.txt")]


def test_fts_tokenizer_keeps_indic_vowel_signs():
    assert "tokenchars" in FTS_TOKENIZE and "ा" in FTS_TOKENIZE and "ാ" in FTS_TOKENIZE


# ---------------------------------------------------------------------------
# Ranking and snippets (pure)
# ---------------------------------------------------------------------------

NOW = 1_800_000_000.0


def test_rrf_prefers_files_found_both_ways():
    info = {1: {"name": "a.txt", "mtime": NOW}, 2: {"name": "b.txt", "mtime": NOW},
            3: {"name": "c.txt", "mtime": NOW}}
    kw = [Hit(1, 10), Hit(2, 20)]
    mn = [Hit(3, 30), Hit(2, 21)]
    out = fuse(kw, mn, [], info, ["zz"], now=NOW)
    assert out[0].file_id == 2 and set(out[0].matched_by) == {"words", "meaning"}
    assert out[0].chunk_id == 20  # keyword passage wins for the snippet


def test_rrf_counts_a_file_once_per_list():
    info = {1: {"name": "a", "mtime": NOW}, 2: {"name": "b", "mtime": NOW}}
    out = fuse([Hit(1, 1), Hit(1, 2), Hit(1, 3), Hit(2, 4)], [], [], info, [], now=NOW)
    assert out[1].ranks["keyword"] == 2


def test_name_and_recency_boosts_break_ties():
    info = {1: {"name": "notes.txt", "mtime": NOW - 900 * 86400},
            2: {"name": "rent receipt.txt", "mtime": NOW - 900 * 86400},
            3: {"name": "notes2.txt", "mtime": NOW}}
    assert fuse([Hit(1, 1), Hit(2, 2)], [], [], info, ["rent"], now=NOW)[0].file_id == 2
    out = fuse([], [Hit(1, 1)], [], info, [], now=NOW) + fuse([], [Hit(3, 1)], [], info, [], now=NOW)
    assert out[1].score > out[0].score
    assert recency_boost(NOW, NOW) > recency_boost(NOW - 365 * 86400, NOW) * 1.9
    assert name_match_fraction("Rent Receipt.pdf", ["rent", "march"]) == 0.5


def test_keep_meaningful_drops_weak_matches():
    scored = [(0.9, Hit(1)), (0.86, Hit(2)), (0.79, Hit(3)), (0.5, Hit(4))]
    assert [h.file_id for h in keep_meaningful(scored, floor=0.8, margin=0.07)] == [1, 2]
    assert keep_meaningful([], 0.8, 0.1) == []


def test_snippet_centres_on_match_and_marks_hits():
    text = ("Intro words. " * 40) + "The monthly Rent is due on the fifth. " + ("Outro. " * 40)
    parts = build_snippet(text, ["rent"], max_chars=120)
    joined = "".join(p["text"] for p in parts)
    assert joined.startswith("… ") and joined.endswith(" …")
    assert [p["text"] for p in parts if p["hit"]] == ["Rent"]


def test_snippet_without_terms_is_the_start():
    parts = build_snippet("short text", [])
    assert parts == [{"text": "short text", "hit": False}]


def test_snippet_has_no_html():
    parts = build_snippet("<script>alert(1)</script> rent", ["rent"])
    assert "".join(p["text"] for p in parts) == "<script>alert(1)</script> rent"  # plain text, UI escapes it


def test_synonyms_find_other_wording(svc, fake_windows):
    make_pdf(fake_windows.documents / "march.pdf", ["Salary slip for March. Net pay 51,200."])
    index(svc, [fake_windows.documents])
    assert paths(run_query(svc, "payslip", mode="words")) == ["march.pdf"]


def test_empty_filtered_result_reports_matches_without_filters(library):
    r = run_query(library, "sunflower in 2001")
    assert r["results"] == [] and r["without_filters"] == 1
    assert run_query(library, "sunflower")["without_filters"] is None


def test_folder_below_an_unrelated_appdata_name_is_allowed(fake_windows, root):
    # Windows CI keeps temp folders under the *runner's* ...\AppData\Local\Temp;
    # only the profile's real AppData (by location) is off limits.
    docs = root / "AppData" / "Local" / "Temp" / "work" / "Docs"
    docs.mkdir(parents=True)
    assert rules.root_problem(str(docs)) is None
    assert rules.root_problem(str(fake_windows.local / "Docs")) == "application data folder"
    assert rules.root_problem(str(root / "AppData" / "node_modules")) is not None


def test_onedrive_online_only_files_are_not_opened(svc, fake_windows, monkeypatch):
    from content_search import indexer as ix
    write(fake_windows.documents / "cloud.txt", "secret cloud contents")
    write(fake_windows.documents / "local.txt", "local contents")
    monkeypatch.setattr(ix, "is_cloud_only", lambda st: st.st_size == len("secret cloud contents"))
    index(svc, [fake_windows.documents])
    assert svc.store.file_row(str(fake_windows.documents / "cloud.txt"))["status"] == "cloud_only"
    assert run_query(svc, "secret")["results"] == []
    assert paths(run_query(svc, "cloud")) == ["cloud.txt"]          # still found by name
    monkeypatch.setattr(ix, "is_cloud_only", lambda st: False)      # user made it available offline
    assert index(svc)["updated"] == 1
    assert paths(run_query(svc, "secret")) == ["cloud.txt"]
