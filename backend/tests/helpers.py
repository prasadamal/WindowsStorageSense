import os
import time
from pathlib import Path

TOKEN = "test-token"
AUTH = {"X-WSS-Token": TOKEN}


def write(path: Path, data: bytes | str = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode()
    path.write_bytes(data)
    return path


def age(path: Path, days: float) -> Path:
    """Set atime and mtime to *days* ago."""
    t = time.time() - days * 86400
    os.utime(path, (t, t))
    return path
