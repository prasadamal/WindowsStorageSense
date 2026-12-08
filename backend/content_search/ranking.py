"""
Hybrid ranking: a pure function, no I/O.

Three ranked lists come in (each best-first, at passage level):

* ``keyword``  passages found by FTS5/BM25 (exact words);
* ``meaning``  passages closest in meaning (cosine similarity);
* ``names``    files whose *name* contains the words.

They are combined with reciprocal-rank fusion (RRF): every list a file appears
in adds ``weight / (K + rank)``. RRF needs no score calibration between BM25
and cosine, which live on unrelated scales. Two small boosts follow: recent
files and files whose name contains the search words rise a little.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Sequence

K = 60
WEIGHTS = {"keyword": 1.0, "meaning": 1.0, "names": 0.8}
NAME_BOOST = 0.012          # all words in the file name
RECENCY_BOOST = 0.004       # a file modified today; halves every RECENCY_HALF_LIFE_DAYS
RECENCY_HALF_LIFE_DAYS = 365


@dataclass
class Hit:
    file_id: int
    chunk_id: Optional[int] = None    # None for a name-only hit


@dataclass
class Ranked:
    file_id: int
    score: float
    chunk_id: Optional[int]           # the passage to show as snippet
    matched_by: list[str] = field(default_factory=list)   # "words", "meaning", "name"
    ranks: dict = field(default_factory=dict)


def name_match_fraction(name: str, terms: Sequence[str]) -> float:
    if not terms:
        return 0.0
    low = name.casefold()
    return sum(1 for t in terms if t.casefold() in low) / len(terms)


def recency_boost(mtime: float, now: float) -> float:
    age_days = max(0.0, (now - mtime) / 86400)
    return RECENCY_BOOST * math.pow(0.5, age_days / RECENCY_HALF_LIFE_DAYS)


def fuse(keyword: Sequence[Hit], meaning: Sequence[Hit], names: Sequence[Hit],
         file_info: dict, terms: Sequence[str], now: float, limit: int = 50) -> list[Ranked]:
    """``file_info``: file_id -> {"name": str, "mtime": float}."""
    out: dict[int, Ranked] = {}
    lists = (("keyword", keyword), ("meaning", meaning), ("names", names))
    labels = {"keyword": "words", "meaning": "meaning", "names": "name"}
    for list_name, hits in lists:
        rank = 0
        seen: set[int] = set()
        for hit in hits:
            if hit.file_id in seen:      # a file counts once per list, at its best passage
                continue
            seen.add(hit.file_id)
            rank += 1
            r = out.get(hit.file_id)
            if r is None:
                r = out[hit.file_id] = Ranked(hit.file_id, 0.0, hit.chunk_id)
            r.score += WEIGHTS[list_name] / (K + rank)
            r.ranks[list_name] = rank
            r.matched_by.append(labels[list_name])
            # keyword passages make the best snippets, then meaning passages
            if r.chunk_id is None and hit.chunk_id is not None:
                r.chunk_id = hit.chunk_id
    for r in out.values():
        info = file_info.get(r.file_id, {})
        frac = name_match_fraction(info.get("name", ""), terms)
        r.score += NAME_BOOST * frac
        if frac and "name" not in r.matched_by:
            r.matched_by.append("name")
        if info.get("mtime"):
            r.score += recency_boost(info["mtime"], now)
    return sorted(out.values(), key=lambda r: (-r.score, r.file_id))[:limit]


def keep_meaningful(scored: Sequence[tuple[float, Hit]], floor: float, margin: float) -> list[Hit]:
    """Drop weak meaning matches: below ``floor`` or far behind the best one."""
    if not scored:
        return []
    best = scored[0][0]
    return [h for s, h in scored if s >= floor and s >= best - margin]
