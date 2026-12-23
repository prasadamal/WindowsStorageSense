"""
Archive engine: open, extract, test and create archives with the bundled
7-Zip (7z, ZIP, RAR, TAR, GZ, BZ2, XZ, ZST, ISO, CAB, WIM, DMG, VHD, ...).

Safety:
* extraction never writes into system or program folders (check_destination);
* existing files are never overwritten unless the user asks for it: the
  default renames the extracted copy;
* 7-Zip refuses entries that try to escape the target folder ("../", absolute
  paths, links pointing outside); the tests check that too;
* on Windows the "downloaded from the internet" mark (Mark-of-the-Web) is
  copied from the archive to the extracted files, so Windows still warns
  before running a downloaded program;
* passwords are never logged.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

import unfinished
import work
from safety import app_data_dir, check_destination, normalize
from tools import IS_WINDOWS, end_with_app, no_window_flags, require_tool

OVERWRITE_FLAGS = {"rename": "-aou", "skip": "-aos", "overwrite": "-aoa"}
CREATE_FORMATS = {"zip": "zip", "7z": "7z", "tar": "tar"}
MAX_ENTRIES = 200_000


class ArchiveError(RuntimeError):
    def __init__(self, message: str, needs_password: bool = False):
        super().__init__(message)
        self.needs_password = needs_password


def _base_args(password: Optional[str], creating: bool = False) -> list[str]:
    """Common switches. The password itself is never put on the command line,
    where any program on the PC could read it from the process list: it is
    written to 7-Zip's standard input instead (see _password_input).

    When reading, 7-Zip asks for a password only if the archive needs one, so
    no switch is passed (a bare -p would mean "empty password"). When creating,
    a bare -p makes 7-Zip ask for it."""
    args = ["-sccUTF-8", "-bb0"]
    if password and creating:
        args.append("-p")
    return args


def _password_input(password: Optional[str]) -> Optional[bytes]:
    """The bytes to write to 7-Zip's standard input for *password*, or None.

    -sccUTF-8 makes 7-Zip read the console as UTF-8. Only "\n" ends the line
    (a "\r" would become part of the password), so this is written as bytes."""
    if not password:
        return None
    if "\n" in password or "\r" in password:
        raise ArchiveError("A password cannot contain a line break")
    return (password + "\n").encode("utf-8")


def _friendly_error(stderr: str, stdout: str = "") -> ArchiveError:
    text = f"{stderr}\n{stdout}"
    # Without a password 7-Zip prompts for one; stdin is closed, so it stops
    # with "Break signaled".
    if "Enter password" in text or "Break signaled" in text or (
            re.search(r"Wrong password|Can not open encrypted archive|encrypted", text, re.I)
            and re.search(r"password", text, re.I)):
        return ArchiveError("This archive is protected by a password", needs_password=True)
    if "Can not open the file as archive" in text or "Cannot open the file as archive" in text:
        return ArchiveError("This file is not an archive, or the archive type is not supported")
    if re.search(r"Unexpected end of archive|missing volume", text, re.I):
        return ArchiveError("The archive is incomplete (a download may have stopped, or a part of a multi-part archive is missing)")
    if re.search(r"CRC Failed|Data Error|Headers Error", text, re.I):
        return ArchiveError("The archive is damaged")
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip() and not ln.startswith("7-Zip")]
    return ArchiveError(lines[-1] if lines else "7-Zip could not process this archive")


def _run_7z(args: list[str], timeout: float = 300,
            password: Optional[str] = None) -> subprocess.CompletedProcess:
    data = _password_input(password)
    # Bytes, not text mode: text mode on Windows would turn "\n" into "\r\n".
    kw = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    r = subprocess.run([require_tool("7z"), *args], capture_output=True, timeout=timeout,
                       creationflags=no_window_flags(), **kw)
    # Decoded by hand, so Windows line ends are turned into "\n" here as text mode did.
    return subprocess.CompletedProcess(r.args, r.returncode,
                                       r.stdout.decode("utf-8", "replace").replace("\r\n", "\n"),
                                       r.stderr.decode("utf-8", "replace").replace("\r\n", "\n"))


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------

def _parse_blocks(text: str) -> list[dict]:
    blocks, current = [], {}
    for line in text.splitlines():
        if not line.strip():
            if current:
                blocks.append(current)
                current = {}
            continue
        if " = " in line:
            k, v = line.split(" = ", 1)
            current[k.strip()] = v
        elif line.endswith(" ="):
            current[line[:-2].strip()] = ""
    if current:
        blocks.append(current)
    return blocks


def _int(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def list_archive(path: str, password: Optional[str] = None) -> dict:
    r = _run_7z(["l", "-slt", *_base_args(password), "--", path], timeout=120, password=password)
    if r.returncode not in (0, 1):
        raise _friendly_error(r.stderr, r.stdout)
    head, sep, body = r.stdout.partition("\n----------\n")
    if not sep:
        raise _friendly_error(r.stderr, r.stdout)
    props = {}
    if "\n--\n" in head:
        blocks = _parse_blocks(head.split("\n--\n", 1)[1])
        props = blocks[0] if blocks else {}
    entries = []
    for b in _parse_blocks(body):
        if "Path" not in b:
            continue
        p = b["Path"].replace("\\", "/")
        is_dir = b.get("Folder") == "+" or "D" in (b.get("Attributes") or "").split(" ")[0]
        entries.append({
            "path": p,
            "name": p.rsplit("/", 1)[-1],
            "dir": is_dir,
            "size": _int(b.get("Size")) or 0,
            "packed": _int(b.get("Packed Size")),
            "modified": b.get("Modified") or None,
            "encrypted": b.get("Encrypted") == "+",
            "method": b.get("Method") or "",
        })
        if len(entries) >= MAX_ENTRIES:
            break
    # Folders that only appear as parents of files.
    known = {e["path"] for e in entries}
    for e in list(entries):
        parts = e["path"].split("/")[:-1]
        for i in range(1, len(parts) + 1):
            folder = "/".join(parts[:i])
            if folder and folder not in known:
                known.add(folder)
                entries.append({"path": folder, "name": parts[i - 1], "dir": True, "size": 0,
                                "packed": None, "modified": None, "encrypted": False, "method": ""})
    files = [e for e in entries if not e["dir"]]
    return {
        "path": path,
        "type": props.get("Type", ""),
        "physical_size": _int(props.get("Physical Size")) or os.path.getsize(path),
        "solid": props.get("Solid") == "+",
        "multivolume": props.get("Multivolume") == "+",
        "encrypted": any(e["encrypted"] for e in files),
        "entries": entries,
        "file_count": len(files),
        "total_size": sum(e["size"] for e in files),
        "truncated": len(entries) >= MAX_ENTRIES,
        "warnings": [ln.strip() for ln in r.stderr.splitlines() if "WARNING" in ln.upper()][:5],
    }


# ---------------------------------------------------------------------------
# Jobs (extract / test / create run in the background with progress)
# ---------------------------------------------------------------------------

class Job:
    def __init__(self, kind: str, args: list[str], cwd: Optional[str] = None, result: Optional[dict] = None,
                 password: Optional[str] = None):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.status = "running"
        self.percent = 0
        self.error: Optional[str] = None
        self.needs_password = False
        self.result = result or {}
        self.started = time.time()
        self.finished: Optional[float] = None
        self._cancel = False
        data = _password_input(password)
        self._proc = subprocess.Popen(
            [require_tool("7z"), *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
            creationflags=no_window_flags(),
        )
        end_with_app(self._proc)
        # What to say if Adukku is closed half-way. Testing changes nothing, so it leaves no note.
        self._note = None
        if kind == "create":
            self._note = unfinished.Note(f"making the archive {self.result.get('archive', '')}", safe=(
                "The archive is not complete, so delete it and make it again. Your files were only read."))
        elif kind == "extract":
            self._note = unfinished.Note(f"unpacking an archive to {self.result.get('dest', '')}", safe=(
                "That folder may be missing files or hold a cut-off one. The archive itself was only read."))
        if data is not None:
            # A password is a few bytes, far below a pipe's buffer: this never blocks.
            try:
                self._proc.stdin.write(data)
                self._proc.stdin.close()
            except OSError:      # 7-Zip already stopped; _pump reports why
                pass
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        err_chunks: list[bytes] = []
        t = threading.Thread(target=lambda: err_chunks.append(self._proc.stderr.read()), daemon=True)
        t.start()
        out = b""
        while True:
            chunk = self._proc.stdout.read1(4096) if hasattr(self._proc.stdout, "read1") else self._proc.stdout.read(4096)
            if not chunk:
                break
            out += chunk
            found = re.findall(rb"(\d{1,3})%", chunk)
            if found:
                self.percent = min(100, int(found[-1]))
        code = self._proc.wait()
        t.join(timeout=5)
        stdout = out.decode("utf-8", "replace")
        stderr = b"".join(err_chunks).decode("utf-8", "replace")
        m = re.search(r"Files: (\d+)", stdout)
        if m:
            self.result["files"] = int(m.group(1))
        m = re.search(r"Folders: (\d+)", stdout)
        if m:
            self.result["folders"] = int(m.group(1))
        if self._cancel:
            self._after_cancel()
            self.status = "cancelled"
        elif code in (0, 1):
            self.status = "done"
            self.percent = 100
            if code == 1:
                self.result["warnings"] = [ln.strip() for ln in stderr.splitlines() if ln.strip()][:10]
        else:
            err = _friendly_error(stderr, stdout)
            self.status = "error"
            self.error = str(err)
            self.needs_password = err.needs_password
        self.finished = time.time()
        if self._note is not None:
            self._note.close()

    def _after_cancel(self) -> None:
        """Say what a stopped job leaves behind; a half-made archive is removed (its
        name was new, so nothing else can have been in it)."""
        if self.kind == "extract":
            self.error = "Stopped. The folder holds what was unpacked so far; the last file may be cut off."
        elif self.kind == "create" and self.result.get("archive"):
            try:
                os.remove(self.result["archive"])
            except FileNotFoundError:
                pass
            except OSError:
                self.error = "Stopped. The unfinished archive is still there; delete it."

    def cancel(self) -> None:
        self._cancel = True
        if self._proc.poll() is None:
            self._proc.kill()

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "status": self.status, "percent": self.percent,
                "error": self.error, "needs_password": self.needs_password, "result": self.result}


_jobs: dict[str, Job] = {}
_jobs_lock = threading.Lock()


def _register(job: Job) -> Job:
    with _jobs_lock:
        _jobs[job.id] = job
        # Forget finished jobs older than an hour.
        cutoff = time.time() - 3600
        for jid in [j.id for j in _jobs.values() if j.finished and j.finished < cutoff]:
            _jobs.pop(jid, None)
    return job


def busy() -> list[str]:
    with _jobs_lock:
        return [{"create": "Making an archive", "extract": "Unpacking an archive"}[j.kind]
                for j in _jobs.values() if j.status == "running" and j.kind in ("create", "extract")]


def stop_all() -> None:
    for job in list(_jobs.values()):
        if job.status == "running":
            job.cancel()


work.background_jobs.append(busy)
work.background_stops.append(stop_all)


def get_job(job_id: str) -> Optional[Job]:
    with _jobs_lock:
        return _jobs.get(job_id)


def wait_job(job: Job, timeout: float = 600) -> Job:
    deadline = time.time() + timeout
    while job.status == "running" and time.time() < deadline:
        time.sleep(0.05)
    return job


# ---------------------------------------------------------------------------
# Extract / test / create
# ---------------------------------------------------------------------------

def default_extract_folder(path: str) -> str:
    """'D:\\x\\photos.zip' -> 'D:\\x\\photos' (multi-part names cleaned up)."""
    name = os.path.basename(path)
    name = re.sub(r"(\.part\d+)?\.rar$|\.7z\.\d{3}$|\.zip\.\d{3}$|\.tar\.(gz|bz2|xz|zst)$", "", name, flags=re.I)
    name = os.path.splitext(name)[0] if name == os.path.basename(path) else name
    return os.path.join(os.path.dirname(path), name or "extracted")


def extract(path: str, dest: str, items: Optional[list[str]] = None, password: Optional[str] = None,
            overwrite: str = "rename") -> Job:
    problem = check_destination(dest)
    if problem:
        raise ArchiveError(f"Cannot extract to {dest}: {problem}")
    if overwrite not in OVERWRITE_FLAGS:
        raise ArchiveError("Unknown overwrite mode")
    os.makedirs(dest, exist_ok=True)
    args = ["x", *_base_args(password), "-bsp1", "-bso1", "-bse2", "-y", OVERWRITE_FLAGS[overwrite],
            f"-o{dest}"]
    if IS_WINDOWS:
        args.append("-snz")  # keep Mark-of-the-Web on extracted files
    if items:
        args.append("-spd")  # item names are literal, not wildcards
    args += ["--", path, *(items or [])]
    return _register(Job("extract", args, result={"dest": dest}, password=password))


def test_archive(path: str, password: Optional[str] = None) -> Job:
    return _register(Job("test", ["t", *_base_args(password), "-bsp1", "-bso1", "-bse2", "--", path],
                         password=password))


def create(paths: list[str], archive_path: str, fmt: str = "zip", level: int = 5,
           password: Optional[str] = None, encrypt_names: bool = True) -> Job:
    if fmt not in CREATE_FORMATS:
        raise ArchiveError("Unsupported archive format")
    if not paths:
        raise ArchiveError("Nothing selected")
    if password and fmt == "zip" and not password.isascii():
        # 7-Zip refuses these for ZIP ("invalid argument"); say why instead.
        raise ArchiveError("ZIP passwords can only use English letters, numbers and symbols. "
                           "Choose the 7z format to use other characters.")
    parents = {normalize(os.path.dirname(os.path.abspath(p))) for p in paths}
    if len(parents) != 1:
        raise ArchiveError("Select items from one folder")
    for p in paths:
        if not os.path.exists(p):
            raise ArchiveError(f"{p} no longer exists")
    problem = check_destination(os.path.dirname(os.path.abspath(archive_path)))
    if problem:
        raise ArchiveError(f"Cannot create the archive there: {problem}")
    target = unique_path(archive_path)
    cwd = os.path.dirname(os.path.abspath(paths[0]))
    level = max(0, min(int(level), 9))
    args = ["a", f"-t{CREATE_FORMATS[fmt]}", *_base_args(password, creating=True), "-bsp1", "-bso1", "-bse2"]
    if fmt != "tar":
        args.append(f"-mx={level}")
    if password and fmt == "zip":
        args.append("-mem=AES256")  # the zip default (ZipCrypto) is easy to crack
    if password and fmt == "7z" and encrypt_names:
        args.append("-mhe=on")
    if IS_WINDOWS:
        args.append("-ssw")  # include files other programs have open
    args += ["--", target, *[os.path.basename(os.path.abspath(p)) for p in paths]]
    return _register(Job("create", args, cwd=cwd, result={"archive": target}, password=password))


def unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    folder, name = os.path.split(path)
    stem, ext = name, ""
    for double in (".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst"):
        if name.lower().endswith(double):
            stem, ext = name[: -len(double)], name[-len(double):]
            break
    else:
        stem, ext = os.path.splitext(name)
    n = 2
    while True:
        candidate = os.path.join(folder, f"{stem} ({n}){ext}")
        if not os.path.exists(candidate):
            return candidate
        n += 1


def extract_for_preview(path: str, item: str, password: Optional[str] = None) -> str:
    """Extract one entry into the preview cache and return its path."""
    st = os.stat(path)
    digest = hashlib.sha1(repr((os.path.abspath(path), st.st_size, int(st.st_mtime), item)).encode()).hexdigest()[:20]
    folder = Path(app_data_dir()) / "cache" / "archive-preview" / digest
    target = folder / os.path.basename(item.replace("\\", "/"))
    if target.exists():
        return str(target)
    folder.mkdir(parents=True, exist_ok=True)
    args = ["e", *_base_args(password), "-y", "-spd", f"-o{folder}"]
    if IS_WINDOWS:
        args.append("-snz")
    r = _run_7z([*args, "--", path, item], timeout=600, password=password)
    if r.returncode not in (0, 1) or not target.exists():
        raise _friendly_error(r.stderr, r.stdout)
    return str(target)
