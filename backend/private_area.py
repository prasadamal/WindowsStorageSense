"""
The Private folder.

Folders the user marks private are moved (whole) into ``My Files\\Private``.
That folder gets a small marker file, ``.adukku-private``, and the Windows
"hidden" attribute. Adukku then:

* never indexes it for search (so it never shows in Find, Home or Coming up);
* never makes picture previews inside it;
* never suggests anything in it for clean-up.

Hidden is not a lock: anyone who turns on "show hidden items" can open it.
For real protection, use the encrypted backup or BitLocker.
"""

from __future__ import annotations

import os

MARKER = ".adukku-private"
_HIDDEN = 0x2


def _set_hidden(path: str) -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(path)
        if attrs != -1 and attrs != 0xFFFFFFFF:
            ctypes.windll.kernel32.SetFileAttributesW(path, attrs | _HIDDEN)
    except Exception:
        pass


def mark(folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    marker = os.path.join(folder, MARKER)
    if not os.path.exists(marker):
        with open(marker, "w", encoding="utf-8") as f:
            f.write("Adukku keeps this folder out of search and previews.\n")
        _set_hidden(marker)
    _set_hidden(folder)


def is_private(path: str, levels: int = 40) -> bool:
    """True when *path* is inside (or is) a folder marked private."""
    p = os.path.abspath(path)
    for _ in range(levels):
        if os.path.isfile(os.path.join(p, MARKER)):
            return True
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent
    return False
