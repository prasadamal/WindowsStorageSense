"""
Running a search: parse the question, ask the keyword index, the meaning
vectors and the file names, fuse the three, and build readable results with
highlighted snippets.
"""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import datetime
from typing import Iterable, Optional

import numpy as np

import safety

from . import embedder as emb_mod
from .query_parser import ParsedQuery, parse
from .ranking import Hit, fuse, keep_meaningful

# Meaning matches below these cosine similarities are noise. The real model
# packs scores into a narrow band (unrelated text still scores ~0.75).
MEANING_FLOOR = {"multilingual-e5-small-int8": 0.82}
MEANING_MARGIN = {"multilingual-e5-small-int8": 0.05}
STUB_FLOOR, STUB_MARGIN = 0.35, 1.0
SNIPPET_CHARS = 260


# ---------------------------------------------------------------------------
# Snippets (pure)
# ---------------------------------------------------------------------------

def _term_regex(terms: Iterable[str]) -> Optional[re.Pattern]:
    parts = sorted({t for t in terms if t}, key=len, reverse=True)
    if not parts:
        return None
    letter = r"\wऀ-෿‌‍"
    return re.compile(rf"(?<![{letter}])(?:{'|'.join(re.escape(p) for p in parts)})[{letter}]*", re.I)


def build_snippet(text: str, terms: Iterable[str], max_chars: int = SNIPPET_CHARS) -> list[dict]:
    """A short excerpt as parts [{"text", "hit"}], centred on the first matching word.

    Parts (not HTML) so the UI can render highlights without injecting markup.
    """
    text = re.sub(r"\s+", " ", text).strip()
    rx = _term_regex(terms)
    first = rx.search(text) if rx else None
    if first is None:
        start = 0
    else:
        start = max(0, first.start() - max_chars // 3)
        if start:
            space = text.find(" ", start)
            start = space + 1 if 0 <= space < first.start() else start
    end = min(len(text), start + max_chars)
    if end < len(text):
        space = text.rfind(" ", start + max_chars // 2, end)
        end = space if space > 0 else end
    window = text[start:end]
    parts: list[dict] = []
    if start > 0:
        parts.append({"text": "… ", "hit": False})
    pos = 0
    if rx:
        for m in rx.finditer(window):
            if m.start() > pos:
                parts.append({"text": window[pos:m.start()], "hit": False})
            parts.append({"text": m.group(0), "hit": True})
            pos = m.end()
    if pos < len(window):
        parts.append({"text": window[pos:], "hit": False})
    if end < len(text):
        parts.append({"text": " …", "hit": False})
    return parts


def fts_query(terms: Iterable[str]) -> str:
    """Build a safe FTS5 query: every word quoted (no operator injection), OR-ed, longer words as prefixes."""
    out = []
    for t in terms:
        t = t.replace('"', "").strip()
        if not t:
            continue
        out.append(f'"{t}"*' if len(t) >= 4 else f'"{t}"')
    return " OR ".join(out)


def why_text(matched_by: list[str], words: list[str]) -> str:
    bits = []
    if "words" in matched_by:
        shown = ", ".join(f"“{w}”" for w in words[:4])
        bits.append(f"contains {shown}" if shown else "contains your words")
    if "meaning" in matched_by:
        bits.append("similar in meaning")
    if "name" in matched_by:
        bits.append("file name matches")
    text = "; ".join(bits) or "matches your filters"
    return text[0].upper() + text[1:]


# ---------------------------------------------------------------------------
# Vector cache
# ---------------------------------------------------------------------------

class VectorCache:
    def __init__(self):
        self._lock = threading.Lock()
        self.key = None
        self.chunk_ids = np.zeros(0, dtype=np.int64)
        self.file_ids = np.zeros(0, dtype=np.int64)
        self.matrix = np.zeros((0, 0), dtype=np.float16)

    def get(self, store):
        key = (str(store.path), store.get_meta("version"), store.get_meta("model_id"))
        with self._lock:
            if key != self.key:
                rows = store.conn.execute("SELECT chunk_id, file_id, vec FROM vectors").fetchall()
                if rows:
                    self.chunk_ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
                    self.file_ids = np.fromiter((r[1] for r in rows), dtype=np.int64, count=len(rows))
                    self.matrix = np.vstack([np.frombuffer(r[2], dtype=np.float16) for r in rows])
                else:
                    self.chunk_ids = self.file_ids = np.zeros(0, dtype=np.int64)
                    self.matrix = np.zeros((0, 0), dtype=np.float16)
                self.key = key
            return self.chunk_ids, self.file_ids, self.matrix


VECTORS = VectorCache()


# ---------------------------------------------------------------------------
# The query
# ---------------------------------------------------------------------------

def _filter_sql(q: ParsedQuery, collection: Optional[str] = None) -> tuple[str, list]:
    where, args = [], []
    if collection:
        where.append("f.id IN (SELECT file_id FROM file_tags WHERE kind='collection' AND tag=?)")
        args.append(collection)
    if q.exts:
        where.append(f"f.ext IN ({','.join('?' * len(q.exts))})")
        args += q.exts
    if q.date_from:
        where.append("f.mtime >= ?")
        args.append(q.date_from)
    if q.date_to:
        where.append("f.mtime < ?")
        args.append(q.date_to)
    if q.min_size:
        where.append("f.size >= ?")
        args.append(q.min_size)
    if q.max_size:
        where.append("f.size <= ?")
        args.append(q.max_size)
    if q.folder:
        name = q.folder.lower().replace("\\", "").replace("/", "")
        where.append("(lower(f.path) LIKE ? ESCAPE '!' OR lower(f.path) LIKE ? ESCAPE '!')")
        esc = name.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        args += [f"%\\{esc}\\%", f"%/{esc}/%"]
    return (" AND ".join(where) or "1"), args


def run_query(service, query: str, ignore: Iterable[str] = (), limit: int = 30,
              now: Optional[datetime] = None, mode: str = "hybrid", collection: Optional[str] = None) -> dict:
    t0 = time.perf_counter()
    store = service.store
    settings = service.settings()
    q = parse(query, now=now, ignore=ignore, extra_folders=settings["folders"])
    filt, fargs = _filter_sql(q, collection)
    conn = store.conn

    keyword: list[Hit] = []
    if q.terms and mode in ("hybrid", "words"):
        try:
            rows = conn.execute(
                f"""SELECT c.id, c.file_id FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid
                    JOIN files f ON f.id = c.file_id
                    WHERE chunks_fts MATCH ? AND {filt} ORDER BY bm25(chunks_fts) LIMIT 400""",
                [fts_query(q.terms + q.extra_terms)] + fargs).fetchall()
            keyword = [Hit(r[1], r[0]) for r in rows]
        except Exception:
            keyword = []

    names: list[Hit] = []
    if q.terms:
        name_terms = q.terms + q.extra_terms
        like = " OR ".join(["f.name LIKE ? ESCAPE '!'"] * len(name_terms))
        largs = ["%" + t.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%" for t in name_terms]
        rows = conn.execute(f"""SELECT f.id FROM files f WHERE ({like}) AND {filt}
                                ORDER BY f.mtime DESC LIMIT 400""", largs + fargs).fetchall()
        names = [Hit(r[0]) for r in rows]
    elif q.has_filters or collection:
        order = "f.size DESC" if (q.min_size or q.max_size) else "f.mtime DESC"
        rows = conn.execute(f"SELECT f.id FROM files f WHERE {filt} ORDER BY {order} LIMIT ?",
                            fargs + [limit]).fetchall()
        names = [Hit(r[0]) for r in rows]

    meaning: list[Hit] = []
    meaning_note = None
    embedder = emb_mod.get_embedder() if settings["semantic_enabled"] else None
    if embedder is not None and q.text and mode in ("hybrid", "meaning"):
        chunk_ids, file_ids, matrix = VECTORS.get(store)
        if len(chunk_ids) and matrix.shape[1] == embedder.dim:
            qv = embedder.embed([q.text], kind="query")[0].astype(np.float32)
            scores = np.empty(len(chunk_ids), dtype=np.float32)
            step = 65536
            for s in range(0, len(chunk_ids), step):
                scores[s:s + step] = matrix[s:s + step].astype(np.float32) @ qv
            if q.has_filters or collection:
                allowed = np.fromiter((r[0] for r in conn.execute(f"SELECT f.id FROM files f WHERE {filt}", fargs)),
                                      dtype=np.int64)
                scores[~np.isin(file_ids, allowed)] = -1.0
            top = np.argsort(-scores)[:300]
            scored = [(float(scores[i]), Hit(int(file_ids[i]), int(chunk_ids[i]))) for i in top if scores[i] > -1]
            mid = embedder.model_id
            floor = MEANING_FLOOR.get(mid, STUB_FLOOR)
            margin = MEANING_MARGIN.get(mid, STUB_MARGIN)
            meaning = keep_meaningful(scored, floor, margin)
    elif embedder is None and settings["semantic_enabled"]:
        meaning_note = emb_mod.embedder_status()["reason"]

    ids = {h.file_id for h in keyword} | {h.file_id for h in meaning} | {h.file_id for h in names}
    info = {}
    if ids:
        for chunk in _batched(list(ids), 900):
            for r in conn.execute(f"SELECT * FROM files WHERE id IN ({','.join('?' * len(chunk))})", chunk):
                info[r["id"]] = dict(r)
    ranked = fuse(keyword, meaning, names, info, q.terms, now=(now or datetime.now()).timestamp(),
                  limit=limit * 2)

    tags_of: dict[int, dict[str, list]] = {}
    for row in conn.execute(f"SELECT file_id, tag, kind FROM file_tags WHERE file_id IN "
                            f"({','.join('?' * len(info))})", list(info)) if info else []:
        tags_of.setdefault(row[0], {}).setdefault(row[2], []).append(row[1])

    results = []
    for r in ranked:
        f = info.get(r.file_id)
        if f is None or not os.path.exists(f["path"]):
            continue  # deleted since the last index run
        chunk = None
        if r.chunk_id is not None:
            chunk = conn.execute("SELECT page, label, text FROM chunks WHERE id=?", (r.chunk_id,)).fetchone()
        snippet = build_snippet(chunk["text"], q.terms + q.extra_terms) if chunk else []
        words = [p["text"].lower() for p in snippet if p["hit"]]
        results.append({
            "path": f["path"], "name": f["name"], "folder": f["folder"], "kind": f["kind"], "ext": f["ext"],
            "size": f["size"], "modified": datetime.fromtimestamp(f["mtime"]).isoformat(timespec="seconds"),
            "page": chunk["page"] if chunk and f["ext"] in (".pdf", ".pptx", ".pptm", ".ppsx", ".potx") else None,
            "label": chunk["label"] if chunk else None,
            "snippet": snippet, "score": round(r.score, 5), "matched_by": r.matched_by,
            "why": why_text(r.matched_by, list(dict.fromkeys(words))),
            "status": f["status"], "note": f["note"],
            "collections": tags_of.get(f["id"], {}).get("collection", []),
            "sensitive": tags_of.get(f["id"], {}).get("sensitive", []),
        })
        if len(results) >= limit:
            break

    # Nothing passed the filters: say whether removing them would help.
    without_filters = None
    if not results and q.chips:
        relaxed = run_query(service, query, ignore=[c["key"] for c in q.chips], limit=limit, now=now, mode=mode,
                            collection=collection)
        without_filters = len(relaxed["results"])

    return {
        "query": q.to_dict(), "collection": collection, "results": results, "without_filters": without_filters, "took_ms": round((time.perf_counter() - t0) * 1000, 1),
        "meaning_used": embedder is not None and bool(meaning), "meaning_note": meaning_note,
        "indexed_files": store.stats()["files"],
    }


def _batched(items, n):
    for i in range(0, len(items), n):
        yield items[i:i + n]


# ---------------------------------------------------------------------------
# Fast path for the File Explorer name search
# ---------------------------------------------------------------------------

def fast_name_search(service, root_path: str, query: str, limit: int = 200) -> Optional[list[str]]:
    """Paths under *root_path* whose name contains *query*, from the index.

    None when the index cannot answer (folder not covered or never indexed), so
    the caller falls back to walking the disk.
    """
    if not query or not root_path or service is None:
        return None
    settings = service.settings()
    if not settings.get("enabled") or not (service.store.get_meta("last_run") or {}).get("finished_at"):
        return None
    root_norm = safety.normalize(root_path)
    covered = any(root_norm == safety.normalize(f) or root_norm.startswith(safety.normalize(f) + "\\")
                  for f in settings["folders"])
    if not covered:
        return None
    esc = query.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    rows = service.store.conn.execute(
        "SELECT path FROM files WHERE name LIKE ? ESCAPE '!' ORDER BY mtime DESC LIMIT ?",
        (f"%{esc}%", limit * 20)).fetchall()
    out = []
    for (path,) in rows:
        n = safety.normalize(path)
        if n.startswith(root_norm + "\\") and os.path.exists(path):
            out.append(path)
            if len(out) >= limit:
                break
    return out
