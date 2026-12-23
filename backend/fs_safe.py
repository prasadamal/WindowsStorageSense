"""
Removing originals and putting things back, without ever leaving a mess.

``remove_verified_tree`` deletes a folder that has already been copied and
checked, *file by file*: read-only files (every git object, many installers)
get their read-only mark cleared first, files in use are skipped, and the
function returns exactly what is still there instead of stopping halfway
like ``shutil.rmtree`` does.

``merge_back`` is the matching Undo: it brings a copy back into a folder that
still partly exists, removing copies that are identical to what is already
there and never replacing anything.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat

CHUNK = 4 << 20
REPARSE_MOUNT_POINT = 0xA0000003


def file_hash(path: str) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def same_file(a: str, b: str) -> bool:
    try:
        return os.path.getsize(a) == os.path.getsize(b) and file_hash(a) == file_hash(b)
    except OSError:
        return False


def is_link(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return os.path.islink(path) or getattr(st, "st_reparse_tag", 0) == REPARSE_MOUNT_POINT


def remove_file(path: str) -> None:
    """Remove one file; clear the read-only mark and retry if needed."""
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        os.remove(path)


def _walk_bottom_up(top: str):
    """(dirpath, dirs, files) deepest first, never entering links or junctions."""
    out = []
    stack = [top]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            out.append((d, [], []))
            continue
        dirs, files = [], []
        for e in entries:
            if is_link(e.path):
                files.append(e.name)      # a link itself is removed, never what it points to
            elif e.is_dir(follow_symlinks=False):
                dirs.append(e.name)
                stack.append(e.path)
            else:
                files.append(e.name)
        out.append((d, dirs, files))
    return reversed(out)


def remove_verified_tree(src: str, copy: str | None = None) -> list[str]:
    """Delete *src* file by file. When *copy* is given, a file is only deleted
    if its counterpart in *copy* matches it byte for byte. Returns the paths
    still left in *src* (empty = fully removed)."""
    left: list[str] = []
    for dirpath, _dirs, files in _walk_bottom_up(src):
        rel = os.path.relpath(dirpath, src)
        for name in files:
            p = os.path.join(dirpath, name)
            if copy is not None and not is_link(p):
                q = os.path.normpath(os.path.join(copy, rel, name))
                if not same_file(p, q):
                    left.append(p)
                    continue
            try:
                if is_link(p) and os.path.isdir(p) and not os.path.islink(p):
                    os.rmdir(p)           # a junction: remove the link only
                else:
                    remove_file(p)
            except OSError:
                left.append(p)
        try:
            os.rmdir(dirpath)
        except OSError:
            try:
                still = os.listdir(dirpath)
            except OSError:
                still = []
            if not still:      # empty but refused (read-only folder): clear the mark and retry
                try:
                    os.chmod(dirpath, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
                    os.rmdir(dirpath)
                except OSError:
                    left.append(dirpath + os.sep)
    return left


def _move_one(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.rename(src, dst)
        return
    except OSError:
        pass
    tmp = dst + ".adukku-part"
    import work                            # here: work uses unfinished, which uses this module
    work.part(tmp)
    shutil.copy2(src, tmp)
    if not same_file(src, tmp):
        os.remove(tmp)
        raise OSError(f"the copy of {os.path.basename(src)} did not match")
    os.rename(tmp, dst)
    remove_file(src)


def merge_back(copy: str, original: str) -> list[str]:
    """Undo for a folder (or file) whose original was only partly removed:
    move everything from *copy* back into *original*. Identical files already
    in *original* just lose their extra copy; a different file with the same
    name is never replaced (it is reported). Returns problems."""
    problems: list[str] = []
    if os.path.isfile(copy) or is_link(copy):
        if os.path.lexists(original):
            if same_file(copy, original):
                remove_file(copy)
            else:
                problems.append(f"{original}: a different file is there now; the copy is kept at {copy}")
        else:
            _move_one(copy, original)
        return problems
    for dirpath, _dirs, files in _walk_bottom_up(copy):
        rel = os.path.relpath(dirpath, copy)
        for name in files:
            a = os.path.join(dirpath, name)
            b = os.path.normpath(os.path.join(original, rel, name))
            try:
                if os.path.lexists(b):
                    if same_file(a, b):
                        remove_file(a)
                    else:
                        problems.append(f"{b}: a different file is there now; the copy is kept at {a}")
                else:
                    _move_one(a, b)
            except OSError as exc:
                problems.append(f"{a}: {exc}")
        try:
            os.rmdir(dirpath)
        except OSError:
            pass
    return problems
