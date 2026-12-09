"""
Text extraction, one extractor per file type.

Every extractor:

* only reads the file;
* works under a time budget (``Deadline``) and size caps, checked as it goes,
  so a huge or hostile file cannot stall the indexer;
* never raises: ``extract()`` turns any failure into a status the UI can show.

Results are a list of ``Segment``s: a piece of text plus where it came from
(PDF page, sheet name, slide number), so a search hit can open the right page.
"""

from __future__ import annotations

import email
import email.policy
import html
import os
import re
import threading
import time
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, Optional
from xml.etree import ElementTree as ET

from file_kinds import IMAGE_EXTS, TEXT_EXTS

MAX_TEXT_CHARS = 2_000_000          # per file, after extraction
MAX_XML_BYTES = 64 * 1024 * 1024    # per member inside an Office zip
MAX_PDF_PAGES = 2000
MAX_OCR_PAGES = 30                  # scanned PDFs: first pages only (OCR is slow)


class ExtractTimeout(Exception):
    pass


class Deadline:
    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds

    def check(self) -> None:
        if time.monotonic() > self.end:
            raise ExtractTimeout("took too long")


@dataclass
class Segment:
    text: str
    page: Optional[int] = None     # PDF page or slide number (1-based)
    label: Optional[str] = None    # sheet name, "Slide 3", "Email body"...


@dataclass
class Extracted:
    segments: list[Segment] = field(default_factory=list)
    status: str = "ok"             # ok | empty | name_only | ocr_off | ocr_unavailable | timeout | error | too_big
    note: str = ""
    ocr_used: bool = False

    @property
    def chars(self) -> int:
        return sum(len(s.text) for s in self.segments)


# ---------------------------------------------------------------------------
# Plain text, Markdown, CSV, code
# ---------------------------------------------------------------------------

PLAIN_EXTS = frozenset(TEXT_EXTS) - {".html", ".htm", ".xhtml", ".env"}
HTML_EXTS = frozenset({".html", ".htm", ".xhtml", ".mht"})
WORD_EXTS = frozenset({".docx", ".docm", ".dotx", ".dotm"})
EXCEL_EXTS = frozenset({".xlsx", ".xlsm", ".xltx", ".xltm"})
SLIDE_EXTS = frozenset({".pptx", ".pptm", ".ppsx", ".potx"})
ODF_EXTS = frozenset({".odt", ".ods", ".odp"})
OCR_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".jfif", ".bmp", ".gif", ".tif", ".tiff",
                            ".webp", ".heic", ".heif"})


def decode_bytes(data: bytes) -> str:
    """Best-effort decode: BOMs, UTF-8, then charset-normalizer's guess."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(data[:1_000_000]).best()
        if best is not None:
            return data.decode(best.encoding, "replace")
    except Exception:
        pass
    return data.decode("cp1252", "replace")


def _read_capped(path: str, limit: int) -> bytes:
    with open(path, "rb") as f:
        return f.read(limit)


def extract_plain(path: str, deadline: Deadline, **_) -> Extracted:
    data = _read_capped(path, MAX_TEXT_CHARS * 2)
    if b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return Extracted(status="name_only", note="binary file")
    deadline.check()
    return Extracted([Segment(decode_bytes(data)[:MAX_TEXT_CHARS])])


# ---------------------------------------------------------------------------
# HTML / EML / RTF
# ---------------------------------------------------------------------------

class _HTMLText(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "head"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "td", "th"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    p = _HTMLText()
    try:
        p.feed(markup)
        p.close()
    except Exception:
        pass
    body = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.parts))
    body = re.sub(r"\n\s*\n+", "\n\n", body).strip()
    return (p.title.strip() + "\n\n" + body).strip() if p.title.strip() else body


def extract_html(path: str, deadline: Deadline, **_) -> Extracted:
    text = html_to_text(decode_bytes(_read_capped(path, MAX_TEXT_CHARS * 2)))
    deadline.check()
    return Extracted([Segment(text[:MAX_TEXT_CHARS])])


def extract_eml(path: str, deadline: Deadline, **_) -> Extracted:
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)
    head = "\n".join(f"{k}: {msg.get(k, '')}" for k in ("Subject", "From", "To", "Date") if msg.get(k))
    bodies = []
    for part in msg.walk():
        deadline.check()
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            content = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            content = decode_bytes(payload)
        bodies.append((ctype, content if ctype == "text/plain" else html_to_text(content)))
    plain = [b for t, b in bodies if t == "text/plain"]
    body = "\n\n".join(plain or [b for _, b in bodies])
    attachments = [p.get_filename() for p in msg.walk() if p.get_content_disposition() == "attachment" and p.get_filename()]
    if attachments:
        body += "\n\nAttachments: " + ", ".join(attachments)
    return Extracted([Segment(head, label="Email header"), Segment(body[:MAX_TEXT_CHARS], label="Email body")])


_RTF_DEST = re.compile(r"\\\*?\\?(fonttbl|colortbl|stylesheet|info|pict|object|themedata|colorschememapping|latentstyles|datastore|xmlnstbl|listtable|listoverridetable|rsidtbl|generator)\b")


def rtf_to_text(rtf: str, deadline: Optional[Deadline] = None) -> str:
    out: list[str] = []
    stack: list[bool] = []
    skipping = False
    i, n = 0, len(rtf)
    uc_skip = 0
    control = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)", re.S)
    while i < n:
        if deadline and i % 50_000 == 0:
            deadline.check()
        ch = rtf[i]
        if ch == "{":
            stack.append(skipping)
            if _RTF_DEST.match(rtf, i + 1):
                skipping = True
            i += 1
        elif ch == "}":
            skipping = stack.pop() if stack else False
            i += 1
        elif ch == "\\":
            m = control.match(rtf, i)
            if not m:
                i += 1
                continue
            i = m.end()
            word, arg, hexv, sym = m.groups()
            if skipping:
                continue
            if hexv:
                if uc_skip:
                    uc_skip -= 1
                else:
                    out.append(bytes([int(hexv, 16)]).decode("cp1252", "replace"))
            elif sym:
                if sym in "\\{}":
                    out.append(sym)
                elif sym == "~":
                    out.append(" ")
            elif word in ("par", "line", "row", "sect", "page"):
                out.append("\n")
            elif word in ("tab", "cell"):
                out.append("\t")
            elif word == "u" and arg:
                code = int(arg)
                out.append(chr(code + 65536 if code < 0 else code))
                uc_skip = 1
        elif ch in "\r\n":
            i += 1
        else:
            if uc_skip:
                uc_skip -= 1          # the plain-text fallback after a \uNNNN escape
            elif not skipping:
                out.append(ch)
            i += 1
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def extract_rtf(path: str, deadline: Deadline, **_) -> Extracted:
    raw = _read_capped(path, 32 * 1024 * 1024).decode("latin-1")
    return Extracted([Segment(rtf_to_text(raw, deadline)[:MAX_TEXT_CHARS])])


# ---------------------------------------------------------------------------
# Office Open XML (read straight from the zip) and OpenDocument
# ---------------------------------------------------------------------------

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _zip_xml(z: zipfile.ZipFile, name: str, deadline: Deadline):
    """Parse one XML member, refusing zip bombs (size is checked while reading)."""
    info = z.getinfo(name)
    if info.file_size > MAX_XML_BYTES:
        raise ValueError(f"{name} is too large")
    with z.open(info) as f:
        data = f.read(MAX_XML_BYTES + 1)
    if len(data) > MAX_XML_BYTES:
        raise ValueError(f"{name} is too large")
    deadline.check()
    if b"<!DOCTYPE" in data[:2048] or b"<!ENTITY" in data[:4096]:
        raise ValueError("unexpected DTD in Office XML")
    return ET.fromstring(data)


def _word_text(root) -> str:
    paras = []
    for p in root.iter(W + "p"):
        bits = []
        for el in p.iter():
            if el.tag == W + "t" and el.text:
                bits.append(el.text)
            elif el.tag == W + "tab":
                bits.append("\t")
            elif el.tag in (W + "br", W + "cr"):
                bits.append("\n")
        paras.append("".join(bits))
    return "\n".join(t for t in paras if t.strip())


def extract_docx(path: str, deadline: Deadline, **_) -> Extracted:
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        segs = [Segment(_word_text(_zip_xml(z, "word/document.xml", deadline)))]
        for extra in sorted(n for n in names if re.match(r"word/(header|footer|footnotes|endnotes|comments)\d*\.xml$", n)):
            text = _word_text(_zip_xml(z, extra, deadline))
            if text.strip():
                segs.append(Segment(text, label=extra.split("/")[-1].split(".")[0].rstrip("0123456789").title()))
    return Extracted(segs)


def _rels(z: zipfile.ZipFile, name: str, deadline: Deadline) -> dict[str, str]:
    if name not in z.namelist():
        return {}
    return {r.get("Id"): r.get("Target", "") for r in _zip_xml(z, name, deadline).iter(PR + "Relationship")}


def extract_xlsx(path: str, deadline: Deadline, **_) -> Extracted:
    segs: list[Segment] = []
    total = 0
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for si in _zip_xml(z, "xl/sharedStrings.xml", deadline).iter(S + "si"):
                shared.append("".join(t.text or "" for t in si.iter(S + "t")))
        rels = _rels(z, "xl/_rels/workbook.xml.rels", deadline)
        wb = _zip_xml(z, "xl/workbook.xml", deadline)
        sheets = []
        for i, sh in enumerate(wb.iter(S + "sheet"), 1):
            target = rels.get(sh.get(R + "id"), f"worksheets/sheet{i}.xml")
            target = target.lstrip("/")
            member = target if target.startswith("xl/") else "xl/" + target
            sheets.append((sh.get("name") or f"Sheet{i}", member))
        for index, (name, member) in enumerate(sheets, 1):
            if member not in names:
                continue
            rows = []
            for row in _zip_xml(z, member, deadline).iter(S + "row"):
                cells = []
                for c in row.iter(S + "c"):
                    t = c.get("t")
                    v = c.find(S + "v")
                    if t == "s" and v is not None and v.text and v.text.isdigit():
                        idx = int(v.text)
                        cells.append(shared[idx] if idx < len(shared) else "")
                    elif t == "inlineStr":
                        cells.append("".join(x.text or "" for x in c.iter(S + "t")))
                    elif v is not None and v.text:
                        cells.append(v.text)
                if cells:
                    rows.append("\t".join(cells))
            text = "\n".join(rows)
            total += len(text)
            segs.append(Segment(text, page=index, label=name))
            if total > MAX_TEXT_CHARS:
                break
    return Extracted(segs)


def extract_pptx(path: str, deadline: Deadline, **_) -> Extracted:
    segs = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        slides = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        for n in slides:
            num = int(re.search(r"(\d+)\.xml$", n).group(1))
            root = _zip_xml(z, n, deadline)
            paras = ["".join(t.text or "" for t in p.iter(A + "t")) for p in root.iter(A + "p")]
            text = "\n".join(p for p in paras if p.strip())
            note = f"ppt/notesSlides/notesSlide{num}.xml"
            if note in names:
                nroot = _zip_xml(z, note, deadline)
                notes = "\n".join("".join(t.text or "" for t in p.iter(A + "t")) for p in nroot.iter(A + "p"))
                if notes.strip():
                    text += "\n" + notes
            segs.append(Segment(text, page=num, label=f"Slide {num}"))
    return Extracted(segs)


def extract_odf(path: str, deadline: Deadline, **_) -> Extracted:
    with zipfile.ZipFile(path) as z:
        root = _zip_xml(z, "content.xml", deadline)
    text_ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    paras = ["".join(p.itertext()) for p in root.iter() if p.tag in (text_ns + "p", text_ns + "h")]
    return Extracted([Segment("\n".join(p for p in paras if p.strip()))])


# ---------------------------------------------------------------------------
# PDF (pypdfium2) with OCR fallback for scanned pages
# ---------------------------------------------------------------------------

# PDFium is not thread-safe: every call goes through this lock.
PDFIUM_LOCK = threading.Lock()


def extract_pdf(path: str, deadline: Deadline, ocr: Optional[Callable] = None, **_) -> Extracted:
    import pypdfium2 as pdfium

    segs: list[Segment] = []
    ocr_used = False
    scanned_pages = 0
    total = 0
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            if "password" in str(exc).lower():
                return Extracted(status="name_only", note="password-protected PDF")
            raise
        try:
            for i in range(min(len(pdf), MAX_PDF_PAGES)):
                deadline.check()
                page = pdf[i]
                try:
                    tp = page.get_textpage()
                    text = tp.get_text_bounded() or ""
                    tp.close()
                    if len(text.strip()) < 20:
                        scanned_pages += 1
                        if ocr is not None and scanned_pages <= MAX_OCR_PAGES:
                            image = page.render(scale=2.0).to_pil()
                            ocr_text = ocr(image) or ""
                            if ocr_text.strip():
                                text = ocr_text
                                ocr_used = True
                finally:
                    page.close()
                text = text.replace("\r\n", "\n").replace("\r", "\n")
                if text.strip():
                    segs.append(Segment(text, page=i + 1))
                    total += len(text)
                    if total > MAX_TEXT_CHARS:
                        break
        finally:
            pdf.close()
    result = Extracted(segs, ocr_used=ocr_used)
    if not segs and scanned_pages:
        result.status = "ocr_off" if ocr is None else "empty"
        result.note = "scanned PDF: turn on photo and scan reading (OCR) to search its text" if ocr is None else "no readable text"
    return result


# ---------------------------------------------------------------------------
# Images (OCR only)
# ---------------------------------------------------------------------------

def extract_image(path: str, deadline: Deadline, ocr: Optional[Callable] = None, **_) -> Extracted:
    if ocr is None:
        return Extracted(status="ocr_off", note="photo text is read only when OCR is on")
    import image_engine
    im = image_engine.open_image(path, max_side=4096)  # HEIC, TIFF... all decoded the same way
    try:
        text = ocr(im) or ""
    finally:
        im.close()
    deadline.check()
    if not text.strip():
        return Extracted(status="empty", note="no text found in the picture", ocr_used=True)
    return Extracted([Segment(text)], ocr_used=True)


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def extractor_for(path: str) -> Optional[Callable]:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return extract_pdf
    if ext in WORD_EXTS:
        return extract_docx
    if ext in EXCEL_EXTS:
        return extract_xlsx
    if ext in SLIDE_EXTS:
        return extract_pptx
    if ext in ODF_EXTS:
        return extract_odf
    if ext in HTML_EXTS:
        return extract_html
    if ext == ".eml":
        return extract_eml
    if ext == ".rtf":
        return extract_rtf
    if ext in OCR_IMAGE_EXTS:
        return extract_image
    if ext in PLAIN_EXTS or ext == "":
        return extract_plain if ext else None
    return None


def can_extract(path: str) -> bool:
    return extractor_for(path) is not None


def extract(path: str, timeout: float = 30.0, ocr: Optional[Callable] = None) -> Extracted:
    """Run the right extractor; never raises."""
    fn = extractor_for(path)
    if fn is None:
        return Extracted(status="name_only", note="file type not read")
    deadline = Deadline(timeout)
    try:
        result = fn(path, deadline, ocr=ocr)
    except ExtractTimeout:
        return Extracted(status="timeout", note=f"took longer than {timeout:g}s")
    except (zipfile.BadZipFile, ET.ParseError) as exc:
        return Extracted(status="error", note=f"damaged file ({exc.__class__.__name__})")
    except PermissionError:
        return Extracted(status="error", note="no permission to read")
    except MemoryError:
        return Extracted(status="error", note="file too large to read")
    except Exception as exc:  # any library error: record it, keep indexing
        return Extracted(status="error", note=f"{exc.__class__.__name__}: {str(exc)[:200]}")
    for seg in result.segments:
        seg.text = _clean(seg.text)
    result.segments = [s for s in result.segments if s.text.strip()]
    if result.status == "ok" and not result.segments:
        result.status = "empty"
    return result


_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean(text: str) -> str:
    return _CTRL.sub(" ", text).replace("\u00ad", "")
