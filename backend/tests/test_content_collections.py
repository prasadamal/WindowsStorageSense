import pytest

from content_fixtures import make_docx, make_pdf
from content_search import collections as c
from content_search import embedder
from content_search.indexer import SearchService
from content_search.search import run_query
from helpers import write

import test_content_index as ti  # reuses its svc fixture helpers
from test_content_index import index, paths, stub_embedder, svc  # noqa: F401


def top(name, text=""):
    return c.classify_document(name, text).primary


@pytest.mark.parametrize("name,text,expected", [
    ("Electricity bill March.pdf", "Amount due Rs 1,200. Due date 5 April. Bill no 8831", "Bills & Receipts"),
    ("form16.pdf", "Form 16 Income Tax Department. Assessment year 2025-26. TDS deducted", "Tax"),
    ("lease.pdf", "Rent agreement between landlord and tenant. Monthly rent. Security deposit", "Home & Property"),
    ("tickets.pdf", "IRCTC e-ticket. Train 16302 Venad Express. Coach S4 berth 32. PNR 4521367890", "Travel"),
    ("scan0042.pdf", "Prescription. Dr Mehta. Tablet Paracetamol 500 mg dosage twice a day", "Medical"),
    ("marksheet.pdf", "University semester results. CGPA 8.4. Roll number 12", "Education"),
    ("policy.pdf", "Health insurance policy number HX-1. Sum insured 5 lakh. Premium due. Nominee", "Insurance"),
    ("statement.pdf", "Bank statement. Account number 12345. IFSC HDFC0001234. Closing balance", "Money & Bank"),
    ("offer letter.docx", "We are pleased to offer you. Salary slip. CTC. Joining date", "Work & Career"),
    ("Screenshot 2026-01-04.png", "", "Screenshots & Photos"),
    ("IMG_2031.jpg", "", "Screenshots & Photos"),
])
def test_documents_land_in_the_right_collection(name, text, expected):
    assert top(name, text) == expected


def test_unrelated_text_is_not_filed():
    assert c.classify_document("notes.txt", "Grocery list: milk, eggs, bread").collections == []
    assert c.classify_document("x.txt", "a bill ") .collections == []   # one weak hit is not enough


def test_a_document_can_belong_to_several_collections():
    t = c.classify_document("rent receipt.pdf", "Rent receipt. Landlord. Tenant. Amount paid. Receipt no 3")
    names = [n for n, _ in t.collections]
    assert "Home & Property" in names and "Bills & Receipts" in names and len(names) <= c.MAX_COLLECTIONS


def test_aadhaar_uses_the_check_digit():
    assert c.verhoeff_valid("234123412346")            # published Verhoeff test vector style number
    assert not c.verhoeff_valid("234123412347")
    assert "aadhaar" in c.sensitive_kinds("Aadhaar 2341 2341 2346")
    assert "aadhaar" not in c.sensitive_kinds("Order 2341 2341 2347")


def test_pan_and_card_kinds_are_detected_but_never_kept():
    t = c.classify_document("scan.pdf", "PAN ABCDE1234F. Card 4539 1488 0343 6467")
    assert set(t.sensitive) == {"pan", "card"}
    assert "ABCDE1234F" not in repr(t) and "4539" not in repr(t)
    assert t.primary == "IDs & Certificates"
    assert c.sensitive_kinds("not a card 1234 5678 9012 3456") == []   # fails Luhn
    assert c.sensitive_kinds("1111 1111 1111 1111") == []              # repeated digits


def test_collections_are_stored_and_searchable(svc, fake_windows):  # noqa: F811
    d = fake_windows.documents
    make_pdf(d / "march.pdf", ["Electricity bill. Amount due Rs 900. Due date 5 April. Bill no 1"])
    write(d / "pan.txt", "Permanent Account Number ABCDE1234F income tax department")
    write(d / "recipe.txt", "Fish curry with coconut oil and curry leaves")
    index(svc, [d])
    counts = svc.store.collection_counts()
    assert counts.get("Bills & Receipts") == 1 and counts.get("Tax") == 1   # a PAN letter is a tax paper
    assert svc.store.sensitive_counts() == {"pan": 1}
    r = run_query(svc, "", collection="Bills & Receipts")
    assert paths(r) == ["march.pdf"] and r["results"][0]["collections"] == ["Bills & Receipts"]
    r = run_query(svc, "income tax", collection="Tax")
    assert paths(r) == ["pan.txt"] and r["results"][0]["sensitive"] == ["pan"]
    assert run_query(svc, "curry", collection="Bills & Receipts")["results"] == []


def test_rules_change_retags_existing_index(svc, fake_windows, monkeypatch):  # noqa: F811
    write(fake_windows.documents / "invoice.txt", "Tax invoice. GST. Invoice no 5. Total amount due")
    index(svc, [fake_windows.documents])
    assert svc.store.collection_counts().get("Bills & Receipts") == 1
    svc.store.clear_tags()
    monkeypatch.setattr(c, "TAGGER_VERSION", 99)
    index(svc)
    assert svc.store.collection_counts().get("Bills & Receipts") == 1


def test_collection_api(db, fake_windows, monkeypatch):
    from fastapi.testclient import TestClient
    import content_search.api as api
    import main
    from helpers import AUTH
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    embedder.reset_cache()
    monkeypatch.setattr(api, "_service", None)
    write(fake_windows.documents / "bill.txt", "Electricity bill. Amount due. Due date. Bill no 4")
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/search/collections").status_code == 401
        client.post("/search/folders", headers=AUTH, json={"folders": [str(fake_windows.documents)]})
        client.post("/search/index/start", headers=AUTH)
        api._service.wait(30)
        r = client.get("/search/collections", headers=AUTH).json()
        assert {x["name"]: x["count"] for x in r["collections"]}["Bills & Receipts"] == 1
        q = client.post("/search/query", headers=AUTH, json={"query": "", "collection": "Bills & Receipts"}).json()
        assert [x["name"] for x in q["results"]] == ["bill.txt"]
        assert client.post("/search/query", headers=AUTH, json={"query": "", "collection": "Nope"}).status_code == 400
        assert client.post("/search/query", headers=AUTH, json={"query": ""}).status_code == 400
    api._service.store.close_all()


def test_sources_endpoint(db, fake_windows, monkeypatch):
    from fastapi.testclient import TestClient
    import content_search.api as api
    import main
    from helpers import AUTH
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    embedder.reset_cache()
    monkeypatch.setattr(api, "_service", None)
    write(fake_windows.downloads / "a.pdf", "x")
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/search/sources").status_code == 401
        client.post("/search/folders", headers=AUTH, json={"folders": [str(fake_windows.downloads)]})
        client.post("/search/index/start", headers=AUTH)
        api._service.wait(30)
        r = client.get("/search/sources", headers=AUTH).json()
        assert r["scanned"] == 1 and set(r) >= {"groups", "unknown", "supported"}
    api._service.store.close_all()
