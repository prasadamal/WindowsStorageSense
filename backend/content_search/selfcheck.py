"""
``main.exe --self-check result.json``: proves that the frozen (PyInstaller)
backend really contains what content search needs. Used by the Windows smoke
test after installing the real installer. Writes JSON because the packaged
backend has no console.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
import traceback


def pdf_bytes(pages: list[str]) -> bytes:
    """A valid PDF with one line of Helvetica text per page ('' = a page with no text, like a scan)."""
    objects: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for i, text in enumerate(pages):
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("cp1252") if text else b"q Q"
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                       f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode())
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _check(results: dict, name: str, fn) -> None:
    t = time.perf_counter()
    try:
        results[name] = {"ok": True, **(fn() or {})}
    except Exception as exc:
        results[name] = {"ok": False, "error": f"{exc.__class__.__name__}: {exc}",
                         "trace": traceback.format_exc(limit=3)}
    results[name]["ms"] = round((time.perf_counter() - t) * 1000)


def run_self_check(out_path: str) -> dict:
    results: dict = {}

    def fts():
        from .store import FTS_TOKENIZE
        c = sqlite3.connect(":memory:")
        c.execute(f'CREATE VIRTUAL TABLE t USING fts5(x, tokenize="{FTS_TOKENIZE}")')
        c.execute("INSERT INTO t VALUES ('यह किरायानामा है')")
        hit = c.execute("SELECT count(*) FROM t WHERE t MATCH '\"किरायानामा\"'").fetchone()[0]
        return {"sqlite": sqlite3.sqlite_version, "indic_words": hit == 1}

    def pdf():
        from . import extractors
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "check.pdf")
            with open(p, "wb") as f:
                f.write(pdf_bytes(["", "Self check page two"]))
            r = extractors.extract(p)
        assert r.segments and r.segments[0].page == 2, r.status
        return {"text": r.segments[0].text}

    def model():
        from . import embedder
        emb = embedder.get_embedder()
        if emb is None:
            raise RuntimeError(embedder.embedder_status()["reason"])
        v = emb.embed(["rent agreement", "किराया समझौता"], kind="passage")
        return {"model": emb.model_id, "dir": str(embedder.find_model_dir()),
                "dim": int(v.shape[1]), "cross_language_similarity": round(float(v[0] @ v[1]), 3)}

    def ocr():
        from . import ocr as ocr_mod
        st = ocr_mod.status()
        if st["available"]:
            from PIL import Image, ImageDraw, ImageFont
            im = Image.new("L", (900, 160), 255)
            try:
                font = ImageFont.truetype("arial.ttf", 64)
            except OSError:
                font = ImageFont.load_default()
            ImageDraw.Draw(im).text((20, 40), "Password 2024", fill=0, font=font)
            st["sample_text"] = ocr_mod.recognize(im)
        return st

    for name, fn in (("fts5", fts), ("pdf", pdf), ("meaning_model", model), ("ocr", ocr)):
        _check(results, name, fn)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    return results
