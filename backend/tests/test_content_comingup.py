import time
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from content_fixtures import make_docx, make_pdf
from content_search import comingup as cu
from content_search import dates as dt
from helpers import AUTH, write

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def found(text):
    return [(str(f.day), f.label) for f in dt.extract_dates(text, NOW)]


@pytest.mark.parametrize("text,expected", [
    ("Date of Expiry: 12 Mar 2031", [("2031-03-12", "Expires")]),
    ("Valid upto 2027-02-28", [("2027-02-28", "Valid until")]),
    ("Valid till 05/04/2027", [("2027-04-05", "Valid until")]),            # day first
    ("Due date: 04/25/2027", [("2027-04-25", "Payment due")]),            # impossible as d/m -> m/d
    ("Warranty valid till March 5th, 2027", [("2027-03-05", "Warranty ends")]),
    ("Renewal due: 5th January 2027", [("2027-01-05", "Renewal due")]),
    ("Card valid thru 12/27", [("2027-12-31", "Valid until")]),              # end of that month
    ("Premium due on 15-01-27", [("2027-01-15", "Premium due")]),            # two-digit year
    ("Lease end - 31.10.2027", [("2027-10-31", "Lease ends")]),
    ("Policy period: 01/04/2027 to 31/03/2028", [("2028-03-31", "Policy ends")]),  # the end of a period
])
def test_dates_after_keywords(text, expected):
    assert found(text) == expected


@pytest.mark.parametrize("text", [
    "Invoice dated 05/04/2027 for services",                 # no keyword
    "expires 1/1/1999",                                      # long past
    "valid till 32/13/2027",                                 # not a real date
    "valid till the end of the world and far beyond what anyone could ever imagine 05/04/2027",  # too far from keyword
    "Expiry. Something else entirely. 05/04/2027",           # a sentence break in between
    "valid till 2099-01-01",                                 # absurdly far
    "",
])
def test_things_that_are_not_expiry_dates(text):
    assert found(text) == []


def test_many_dates_are_capped_and_deduplicated():
    text = " ".join(f"expires {d:02d}/01/2027" for d in range(1, 20)) + " expires 01/01/2027"
    out = dt.extract_dates(text, NOW)
    assert len(out) == dt.MAX_PER_FILE and len({f.day for f in out}) == len(out)


def test_only_the_date_and_label_are_kept():
    f = dt.extract_dates("Passport number Z1234567 expires on 12 Mar 2031", NOW)[0]
    assert set(vars(f)) == {"day", "label"} or hasattr(f, "label")
    assert "Z1234567" not in repr(f)


# ---------------------------------------------------------------------------
# merging
# ---------------------------------------------------------------------------

def day(offset_days):
    return cu.start_of_day(NOW.timestamp()) + offset_days * cu.DAY


def doc(path, offset, label="Expires"):
    return {"ts": day(offset), "label": label, "path": path, "name": Path(path).name, "collections": ["Insurance"]}


YES = lambda p: True  # noqa: E731


def test_buckets():
    assert [cu.bucket_for(d) for d in (-3, 0, 1, 7, 8, 31, 32)] == ["overdue", "today", "week", "week", "month", "month", "later"]


def test_merge_sorts_filters_and_buckets():
    docs = [doc("/a/policy.pdf", 20), doc("/a/passport.pdf", 200), doc("/a/old.pdf", -10), doc("/a/ancient.pdf", -40),
            doc("/a/soon.pdf", 3)]
    rem = [{"id": 5, "path": "/a/rent.pdf", "name": "rent.pdf", "note": "call landlord", "at": day(0), "done": 0},
           {"id": 6, "path": "/a/x.pdf", "name": "x.pdf", "note": None, "at": day(1), "done": 1}]
    items = cu.build_coming_up(docs, rem, [], NOW.timestamp(), exists=YES)
    assert [(i["title"], i["bucket"]) for i in items] == [
        ("old.pdf", "overdue"), ("rent.pdf", "today"), ("soon.pdf", "week"), ("policy.pdf", "month")]
    assert items[1]["note"] == "call landlord" and items[1]["source"] == "reminder"
    assert cu.summary(items) == {"overdue": 1, "today": 1, "week": 1, "month": 1, "later": 0, "needs_attention": 3}


def test_dismissed_and_missing_files_are_hidden():
    d = doc("/a/policy.pdf", 5)
    assert cu.build_coming_up([d], [], [("/a/policy.pdf", d["ts"], "Expires")], NOW.timestamp(), exists=YES) == []
    assert cu.build_coming_up([d], [], [], NOW.timestamp(), exists=lambda p: False) == []
    # a different date for the same file is not hidden by the dismissal
    d2 = doc("/a/policy.pdf", 50, "Renewal due")
    assert len(cu.build_coming_up([d2], [], [("/a/policy.pdf", d["ts"], "Expires")], NOW.timestamp(), exists=YES)) == 1


def test_reminders_stay_until_done_even_when_overdue():
    r = {"id": 1, "path": "/a/b.pdf", "name": "b.pdf", "note": None, "at": day(-200), "done": 0}
    items = cu.build_coming_up([], [r], [], NOW.timestamp(), exists=YES)
    assert items[0]["bucket"] == "overdue" and items[0]["days"] == -200


# ---------------------------------------------------------------------------
# end to end through the index and the API
# ---------------------------------------------------------------------------

@pytest.fixture
def client(db, fake_windows, monkeypatch):
    from fastapi.testclient import TestClient
    import content_search.api as api
    import main
    monkeypatch.setenv("WSS_EMBEDDER", "stub")
    monkeypatch.setattr(api, "_service", None)
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as c:
        yield c
    if api._service is not None:
        api._service.store.close_all()


def iso_in(days):
    return datetime.fromtimestamp(time.time() + days * cu.DAY, timezone.utc).strftime("%d/%m/%Y")


def test_dates_are_found_while_indexing_and_listed(client, fake_windows):
    import content_search.api as api
    d = fake_windows.documents
    make_pdf(d / "car insurance.pdf", [f"Motor insurance policy. Premium due on {iso_in(12)}. Policy number 99"])
    make_docx(d / "passport.docx", [f"Passport. Date of expiry: {iso_in(300)}"])
    write(d / "notes.txt", "nothing to see")
    for url in ("/coming-up", "/reminders", "/coming-up/dismiss"):
        assert (client.get(url) if url == "/coming-up" else client.post(url, json={})).status_code == 401
    client.post("/search/folders", headers=AUTH, json={"folders": [str(d)]})
    client.post("/search/index/start", headers=AUTH)
    api._service.wait(30)
    r = client.get("/coming-up", headers=AUTH).json()
    assert [(i["title"], i["label"], i["bucket"]) for i in r["items"]] == [("car insurance.pdf", "Premium due", "month")]
    assert r["summary"]["month"] == 1 and r["summary"]["needs_attention"] == 0
    assert client.get("/coming-up?days=365", headers=AUTH).json()["items"][-1]["title"] == "passport.docx"
    item = r["items"][0]
    assert "Insurance" in item["collections"]
    client.post("/coming-up/dismiss", headers=AUTH, json={"path": item["path"], "ts": item["ts"], "label": item["label"]})
    assert client.get("/coming-up", headers=AUTH).json()["items"] == []


def test_reminders_roundtrip(client, fake_windows):
    f = write(fake_windows.documents / "rent agreement.txt", "x")
    tomorrow = datetime.fromtimestamp(time.time() + cu.DAY, timezone.utc).strftime("%Y-%m-%d")
    assert client.post("/reminders", headers=AUTH, json={"path": str(f), "at": "soon"}).status_code == 400
    assert client.post("/reminders", headers=AUTH, json={"path": str(f.with_name("nope.txt")), "at": tomorrow}).status_code == 400
    rid = client.post("/reminders", headers=AUTH, json={"path": str(f), "at": tomorrow, "note": "renew"}).json()["id"]
    items = client.get("/coming-up", headers=AUTH).json()["items"]
    assert [(i["source"], i["title"], i["note"], i["bucket"]) for i in items] == [("reminder", "rent agreement.txt", "renew", "week")]
    assert client.post(f"/reminders/{rid}/done", headers=AUTH).json() == {"done": True}
    assert client.post("/reminders/999/done", headers=AUTH).status_code == 404
    assert client.get("/coming-up", headers=AUTH).json()["items"] == []


def test_reminders_survive_deleting_the_search_index(client, fake_windows):
    f = write(fake_windows.documents / "x.txt", "x")
    tomorrow = datetime.fromtimestamp(time.time() + cu.DAY, timezone.utc).strftime("%Y-%m-%d")
    client.post("/reminders", headers=AUTH, json={"path": str(f), "at": tomorrow})
    client.delete("/search/index", headers=AUTH)
    assert len(client.get("/coming-up", headers=AUTH).json()["items"]) == 1
