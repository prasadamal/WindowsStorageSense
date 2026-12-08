"""
Split extracted text into passages of roughly 300-500 tokens.

Passages follow paragraph and sentence boundaries where possible, never cross a
page/sheet/slide, overlap slightly so a phrase cut at a boundary still
matches, and remember their character offsets in the source segment.

Tokens are estimated without a tokenizer: the multilingual model uses about
one token per 4 characters of English and about one per 2 characters of
Hindi or Malayalam.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

TARGET_TOKENS = 380
MAX_TOKENS = 480
MIN_TOKENS = 40
OVERLAP_TOKENS = 40


@dataclass
class Chunk:
    text: str
    page: Optional[int]
    label: Optional[str]
    start: int
    end: int
    ordinal: int = 0


def estimate_tokens(text: str) -> int:
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return max(1, round(ascii_n / 4 + (len(text) - ascii_n) / 2))


# A "piece" ends after a paragraph break or a sentence end (also Devanagari danda).
_PIECE = re.compile(r".+?(?:\n\s*\n|[.!?।॥](?=\s)|\n|$)", re.S)


def _pieces(text: str) -> Iterable[tuple[int, int]]:
    for m in _PIECE.finditer(text):
        if m.end() > m.start():
            yield m.start(), m.end()


def _split_long(start: int, end: int, text: str) -> Iterable[tuple[int, int]]:
    """Hard-split a piece that alone exceeds MAX_TOKENS, preferring spaces."""
    pos = start
    while pos < end:
        # characters for MAX_TOKENS at this text's density
        density = estimate_tokens(text[pos:min(end, pos + 2000)]) / max(1, min(end, pos + 2000) - pos)
        step = max(200, int(MAX_TOKENS / max(density, 0.05)))
        cut = min(end, pos + step)
        if cut < end:
            space = text.rfind(" ", pos + step // 2, cut)
            if space > pos:
                cut = space + 1
        yield pos, cut
        pos = cut


def chunk_segment(text: str, page=None, label=None) -> list[Chunk]:
    spans: list[tuple[int, int]] = []
    for s, e in _pieces(text):
        if estimate_tokens(text[s:e]) > MAX_TOKENS:
            spans.extend(_split_long(s, e, text))
        else:
            spans.append((s, e))

    chunks: list[Chunk] = []
    cur: list[tuple[int, int]] = []
    cur_tokens = 0
    for span in spans:
        t = estimate_tokens(text[span[0]:span[1]])
        if cur and cur_tokens + t > TARGET_TOKENS:
            chunks.append(_make(text, cur, page, label))
            # carry the tail over as overlap
            tail, tail_tokens = [], 0
            for sp in reversed(cur):
                tt = estimate_tokens(text[sp[0]:sp[1]])
                if tail_tokens + tt > OVERLAP_TOKENS:
                    break
                tail.insert(0, sp)
                tail_tokens += tt
            cur, cur_tokens = tail, tail_tokens
        cur.append(span)
        cur_tokens += t
    if cur:
        last = _make(text, cur, page, label)
        # fold a tiny trailing passage into the previous one
        if chunks and estimate_tokens(last.text) < MIN_TOKENS and last.start < chunks[-1].end + 1:
            prev = chunks[-1]
            merged_end = max(prev.end, last.end)
            if estimate_tokens(text[prev.start:merged_end]) <= MAX_TOKENS:
                chunks[-1] = Chunk(text[prev.start:merged_end].strip(), page, label, prev.start, merged_end)
            else:
                chunks.append(last)
        elif last.text:
            chunks.append(last)
    return [c for c in chunks if c.text]


def _make(text: str, spans, page, label) -> Chunk:
    s, e = spans[0][0], spans[-1][1]
    return Chunk(text[s:e].strip(), page, label, s, e)


def chunk_segments(segments) -> list[Chunk]:
    out: list[Chunk] = []
    for seg in segments:
        out.extend(chunk_segment(seg.text, seg.page, seg.label))
    for i, c in enumerate(out):
        c.ordinal = i
    return out
