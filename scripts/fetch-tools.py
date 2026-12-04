"""
Download the pinned FFmpeg and 7-Zip builds that ship with the Windows app and
unpack the parts the app uses into backend/tools/.

Every download is checked against a pinned SHA-256, so a changed or tampered
file stops the build. To update a tool, change its URL and hash together
(7-Zip in particular gets security fixes often: keep it current).

Usage (from the repository root, on Windows):
    python scripts/fetch-tools.py

On Linux/macOS the app uses ffmpeg/ffprobe/7z from PATH instead; this script
then only reports what it found.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "backend" / "tools"
CACHE = ROOT / ".tools-cache"

FFMPEG = {
    "url": "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip",
    "sha256": "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd",
    "files": {  # path inside the zip -> name in backend/tools
        "ffmpeg-9.1-essentials_build/bin/ffmpeg.exe": "ffmpeg.exe",
        "ffmpeg-9.1-essentials_build/bin/ffprobe.exe": "ffprobe.exe",
        "ffmpeg-9.1-essentials_build/LICENSE": "FFMPEG-LICENSE.txt",
        "ffmpeg-9.1-essentials_build/README.txt": "FFMPEG-README.txt",
    },
}

SEVEN_ZIP = {
    "url": "https://github.com/ip7z/7zip/releases/download/26.06/7z2606-x64.exe",
    "sha256": "9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec",
    "files": {
        "7z.exe": "7z.exe",
        "7z.dll": "7z.dll",
        "License.txt": "7ZIP-LICENSE.txt",
    },
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(spec: dict) -> Path:
    CACHE.mkdir(exist_ok=True)
    target = CACHE / spec["url"].rsplit("/", 1)[-1]
    if target.exists() and sha256(target) == spec["sha256"]:
        print(f"[ok] cached {target.name}")
        return target
    print(f"[..] downloading {spec['url']}")
    tmp = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(spec["url"], timeout=120) as resp, open(tmp, "wb") as out:
        shutil.copyfileobj(resp, out)
    actual = sha256(tmp)
    if actual != spec["sha256"]:
        tmp.unlink()
        sys.exit(f"[X] SHA-256 mismatch for {target.name}: expected {spec['sha256']}, got {actual}")
    tmp.replace(target)
    print(f"[ok] {target.name} verified")
    return target


def seven_zip_for_unpacking() -> str:
    for candidate in (shutil.which("7z"), r"C:\Program Files\7-Zip\7z.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    sys.exit("[X] 7-Zip is needed to unpack the 7-Zip installer (it is preinstalled on GitHub's Windows runners).")


def fetch_ffmpeg() -> None:
    archive = download(FFMPEG)
    with zipfile.ZipFile(archive) as z:
        for inner, name in FFMPEG["files"].items():
            with z.open(inner) as src, open(DEST / name, "wb") as dst:
                shutil.copyfileobj(src, dst)
    print("[ok] ffmpeg.exe, ffprobe.exe")


def fetch_7zip() -> None:
    installer = download(SEVEN_ZIP)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([seven_zip_for_unpacking(), "x", "-y", f"-o{tmp}", str(installer)],
                       check=True, stdout=subprocess.DEVNULL)
        for inner, name in SEVEN_ZIP["files"].items():
            shutil.copyfile(Path(tmp) / inner, DEST / name)
    print("[ok] 7z.exe, 7z.dll")


def main() -> None:
    if sys.platform != "win32":
        print("Not on Windows: the app will use ffmpeg, ffprobe and 7z from PATH.")
        for tool in ("ffmpeg", "ffprobe", "7z"):
            print(f"  {tool}: {shutil.which(tool) or 'NOT FOUND'}")
        return
    DEST.mkdir(parents=True, exist_ok=True)
    fetch_ffmpeg()
    fetch_7zip()
    shutil.copyfile(ROOT / "THIRD_PARTY_NOTICES.md", DEST / "THIRD_PARTY_NOTICES.md")
    print(f"[ok] tools ready in {DEST}")


if __name__ == "__main__":
    main()
