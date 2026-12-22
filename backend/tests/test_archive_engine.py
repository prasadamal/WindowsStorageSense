"""
Direct tests for archive_engine: the password never reaches the command line,
wrong passwords are reported as such, and archives cannot write outside the
folder they are extracted to (../ entries, absolute paths, links).

The tests that run 7-Zip skip when it is not installed; Windows CI bundles it.
"""

import io
import os
import subprocess
import tarfile
import zipfile

import pytest

import archive_engine as ae
from tools import tool_status

PASSWORD = "Mönsoon Kochi-7 ✓"     # spaces and non-ASCII on purpose

needs_7z = pytest.mark.skipif(not tool_status()["7z"], reason="7-Zip is not installed; Windows CI bundles it")


# ---------------------------------------------------------------------------
# No 7-Zip needed: what is passed to the process
# ---------------------------------------------------------------------------

class _FakePopen:
    calls: list = []

    def __init__(self, args, **kw):
        self.args = args
        self.kw = kw
        self.written = b""
        _FakePopen.calls.append(self)
        self.stdin = self if kw.get("stdin") == subprocess.PIPE else None
        self.stdout = io.BytesIO(b"Everything is Ok\n")
        self.stderr = io.BytesIO(b"")

    def write(self, data):
        self.written += data

    def close(self):
        pass

    def wait(self):
        return 0

    def poll(self):
        return 0


@pytest.fixture
def fake_7z(monkeypatch, fake_windows):
    _FakePopen.calls = []
    runs = []

    def fake_run(args, **kw):
        runs.append((args, kw))
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(ae, "require_tool", lambda name: "7z")
    monkeypatch.setattr(ae.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(ae.subprocess, "run", fake_run)
    return runs


def _no_password_in(args):
    return all(PASSWORD not in str(a) and not str(a).startswith("-p" + PASSWORD[:3]) for a in args)


def test_password_goes_to_stdin_not_the_command_line(fake_7z, fake_windows):
    src = fake_windows.documents / "a.txt"
    src.write_text("x")
    dest = fake_windows.documents / "out"
    for job in (ae.create([str(src)], str(fake_windows.documents / "a.7z"), fmt="7z", password=PASSWORD),
                ae.extract(str(fake_windows.documents / "a.7z"), str(dest), password=PASSWORD),
                ae.test_archive(str(fake_windows.documents / "a.7z"), password=PASSWORD)):
        ae.wait_job(job, timeout=5)
    with pytest.raises(ae.ArchiveError):     # the fake 7-Zip prints no listing
        ae.list_archive(str(fake_windows.documents / "a.7z"), password=PASSWORD)

    assert len(_FakePopen.calls) == 3 and len(fake_7z) == 1
    for call in _FakePopen.calls:
        assert _no_password_in(call.args)
        assert call.written == (PASSWORD + "\n").encode("utf-8")
        assert "-sccUTF-8" in call.args
    run_args, run_kw = fake_7z[0]
    assert _no_password_in(run_args) and run_kw["input"] == (PASSWORD + "\n").encode("utf-8")
    # Creating asks with a bare -p; reading never passes -p (it would mean "empty password").
    assert "-p" in _FakePopen.calls[0].args
    assert not any(a.startswith("-p") for a in _FakePopen.calls[1].args + _FakePopen.calls[2].args + run_args)


def test_no_password_means_no_stdin(fake_7z, fake_windows):
    job = ae.test_archive(str(fake_windows.documents / "a.zip"))
    ae.wait_job(job, timeout=5)
    assert _FakePopen.calls[0].kw["stdin"] == subprocess.DEVNULL
    assert not any(a.startswith("-p") for a in _FakePopen.calls[0].args)


def test_password_with_a_line_break_is_refused(fake_7z, fake_windows):
    with pytest.raises(ae.ArchiveError):
        ae.test_archive(str(fake_windows.documents / "a.zip"), password="one\ntwo")


def test_non_ascii_zip_password_gets_a_clear_message(fake_7z, fake_windows):
    src = fake_windows.documents / "a.txt"
    src.write_text("x")
    with pytest.raises(ae.ArchiveError, match="7z"):
        ae.create([str(src)], str(fake_windows.documents / "a.zip"), fmt="zip", password=PASSWORD)


def test_papers_backup_args_hold_no_password():
    import papers_backup as pb
    args = pb.build_args("list.txt", "out.7z")
    assert "-p" in args and "-sccUTF-8" in args
    assert not any(a.startswith("-p") and a != "-p" for a in args)


# ---------------------------------------------------------------------------
# With the real 7-Zip
# ---------------------------------------------------------------------------

def _done(job):
    ae.wait_job(job, timeout=120)
    return job


@needs_7z
@pytest.mark.parametrize("fmt", ["7z", "zip"])
def test_encrypted_round_trip_and_wrong_password(fake_windows, fmt):
    password = PASSWORD if fmt == "7z" else "Monsoon Kochi-7"    # ZIP passwords are ASCII only
    folder = fake_windows.documents / "secret"
    folder.mkdir()
    (folder / "one.txt").write_text("first", encoding="utf-8")
    (folder / "two.txt").write_text("second", encoding="utf-8")
    job = _done(ae.create([str(folder)], str(fake_windows.documents / f"secret.{fmt}"), fmt=fmt, password=password))
    assert job.status == "done", job.error
    archive = job.result["archive"]

    if fmt == "7z":     # file names are encrypted too: no listing without the password
        with pytest.raises(ae.ArchiveError) as err:
            ae.list_archive(archive)
        assert err.value.needs_password
    names = {e["path"].replace("\\", "/") for e in ae.list_archive(archive, password=password)["entries"]}
    assert {"secret/one.txt", "secret/two.txt"} <= names

    wrong = _done(ae.extract(archive, str(fake_windows.documents / "wrong"), password="not it"))
    assert wrong.status == "error" and wrong.needs_password
    missing = _done(ae.test_archive(archive))
    assert missing.status == "error" and missing.needs_password

    out = fake_windows.documents / "right"
    ok = _done(ae.extract(archive, str(out), password=password))
    assert ok.status == "done", ok.error
    assert (out / "secret" / "one.txt").read_text(encoding="utf-8") == "first"
    assert (out / "secret" / "two.txt").read_text(encoding="utf-8") == "second"
    assert _done(ae.test_archive(archive, password=password)).status == "done"


def _files_outside(dest, top):
    inside = os.path.realpath(dest)
    found = []
    for base, _dirs, files in os.walk(top):
        for f in files:
            p = os.path.realpath(os.path.join(base, f))
            if not p.startswith(inside + os.sep):
                found.append(p)
    return found


@needs_7z
def test_zip_slip_entries_stay_inside(fake_windows):
    work = fake_windows.documents / "work"
    work.mkdir()
    archive = work / "evil.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("../escaped.txt", "bad")
        z.writestr("../../escaped2.txt", "bad")
        z.writestr("/abs-escaped.txt", "bad")
        z.writestr("fine/ok.txt", "good")
    dest = work / "out"
    before = set(_files_outside(dest, fake_windows.documents))
    _done(ae.extract(str(archive), str(dest)))
    assert (dest / "fine" / "ok.txt").read_text() == "good"
    assert set(_files_outside(dest, fake_windows.documents)) == before   # only the archive itself
    assert not (fake_windows.documents / "escaped.txt").exists()
    assert not (fake_windows.home / "escaped2.txt").exists()


@needs_7z
def test_links_cannot_write_outside(fake_windows):
    work = fake_windows.documents / "work"
    work.mkdir()
    outside = fake_windows.documents / "outside"
    outside.mkdir()
    archive = work / "links.tar"
    with tarfile.open(archive, "w") as t:
        link = tarfile.TarInfo("link")
        link.type = tarfile.SYMTYPE
        link.linkname = str(outside)            # absolute link out of the folder
        t.addfile(link)
        rel = tarfile.TarInfo("rel")
        rel.type = tarfile.SYMTYPE
        rel.linkname = "../outside"             # relative link out of the folder
        t.addfile(rel)
        for name in ("link/planted.txt", "rel/planted2.txt"):
            data = b"bad"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    dest = work / "out"
    _done(ae.extract(str(archive), str(dest)))
    assert list(outside.iterdir()) == []
