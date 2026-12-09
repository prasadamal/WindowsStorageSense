"""
Turning text into "meaning vectors".

``Embedder`` is the interface. Two implementations:

* ``OnnxEmbedder`` runs the bundled multilingual-e5-small model (quantized,
  ONNX Runtime, CPU only). Works for English, Hindi, Malayalam and ~90 other
  languages, including a query in one language finding a document in another.
* ``StubEmbedder`` is deterministic and dependency-free, for tests and CI. It
  hashes words and character trigrams into a vector, so texts that share words
  score as similar. It knows nothing about meaning.

``get_embedder()`` returns the real model when its files are present, else
None (search then works on words only and says so).
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import threading
from pathlib import Path
from typing import Optional, Protocol, Sequence

import numpy as np

MODEL_DIR_NAME = "multilingual-e5-small"
MODEL_FILE = "model_quantized.onnx"
TOKENIZER_FILE = "tokenizer.json"
MAX_SEQ = 512


class Embedder(Protocol):
    model_id: str
    dim: int

    def embed(self, texts: Sequence[str], kind: str = "passage") -> np.ndarray:
        """Unit-length float32 vectors, one row per text. kind: 'passage' | 'query'."""


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)


class StubEmbedder:
    model_id = "stub-hash-v1"

    def __init__(self, dim: int = 64):
        self.dim = dim

    def _features(self, text: str):
        words = re.findall(r"\w+", text.casefold())
        for w in words:
            yield "w:" + w, 1.0
            padded = f"#{w}#"
            for i in range(len(padded) - 2):
                yield "t:" + padded[i:i + 3], 0.3

    def embed(self, texts, kind="passage"):
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for feat, weight in self._features(text):
                h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
                out[row, h % self.dim] += weight if (h >> 32) & 1 else -weight
        return _normalize(out)


class OnnxEmbedder:
    """multilingual-e5-small: needs 'query: ' / 'passage: ' prefixes, mean pooling."""

    def __init__(self, model_dir: Path, threads: int = 2):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.model_dir = Path(model_dir)
        self.model_id = "multilingual-e5-small-int8"
        self.dim = 384
        self.tokenizer = Tokenizer.from_file(str(self.model_dir / TOKENIZER_FILE))
        self.tokenizer.enable_truncation(MAX_SEQ)
        self.tokenizer.enable_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)  # leave the rest of the CPU to the user
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(self.model_dir / MODEL_FILE), opts,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}
        self._lock = threading.Lock()

    def embed(self, texts, kind="passage"):
        prefix = "query: " if kind == "query" else "passage: "
        out = []
        for start in range(0, len(texts), 16):
            batch = [prefix + t for t in texts[start:start + 16]]
            enc = self.tokenizer.encode_batch(batch)
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            with self._lock:
                hidden = self.session.run(None, feed)[0]
            summed = (hidden * mask[..., None]).sum(axis=1)
            out.append(summed / np.maximum(mask.sum(axis=1, keepdims=True), 1))
        if not out:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _normalize(np.vstack(out))


def model_search_paths() -> list[Path]:
    """Where the bundled model may live, in order."""
    paths = []
    env = os.environ.get("WSS_MODEL_DIR")
    if env:
        paths.append(Path(env))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).parent
        # installed app: resources/backend/main.exe and resources/models/...
        paths += [exe_dir.parent / "models" / MODEL_DIR_NAME, exe_dir / "models" / MODEL_DIR_NAME]
    here = Path(__file__).resolve().parent.parent
    paths.append(here / "models" / MODEL_DIR_NAME)
    return paths


def find_model_dir() -> Optional[Path]:
    for p in model_search_paths():
        if (p / MODEL_FILE).is_file() and (p / TOKENIZER_FILE).is_file():
            return p
    return None


_cached: dict = {}
_cache_lock = threading.Lock()


def get_embedder() -> Optional[Embedder]:
    """The real model if bundled and loadable; None otherwise (words-only search)."""
    if os.environ.get("WSS_EMBEDDER") == "stub":
        return StubEmbedder()
    with _cache_lock:
        if "embedder" in _cached:
            return _cached["embedder"]
        emb, reason = None, ""
        model_dir = find_model_dir()
        if model_dir is None:
            reason = "The meaning model is not installed with this build; searching by words only."
        else:
            try:
                emb = OnnxEmbedder(model_dir, threads=max(1, min(2, (os.cpu_count() or 2) // 2)))
            except Exception as exc:
                reason = f"The meaning model could not start ({exc.__class__.__name__}: {exc})"
        _cached["embedder"], _cached["reason"] = emb, reason
        return emb


def embedder_status() -> dict:
    emb = get_embedder()
    return {"available": emb is not None, "model": getattr(emb, "model_id", None),
            "reason": _cached.get("reason", "")}


def reset_cache() -> None:
    with _cache_lock:
        _cached.clear()
