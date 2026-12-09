"""
Runs the real multilingual model, only when its files are present
(backend/models/multilingual-e5-small, fetched by scripts/fetch-tools.py, or
WSS_MODEL_DIR). Everything else uses the stub embedder.
"""

import numpy as np
import pytest

from content_search import embedder
from content_search.search import MEANING_FLOOR

MODEL = embedder.find_model_dir()
pytestmark = pytest.mark.skipif(MODEL is None, reason="meaning model not downloaded (run scripts/fetch-tools.py)")

DOCS = {
    "rent": "This rental agreement is made between the landlord and the tenant. Monthly rent is Rs 15,000.",
    "pan": "Permanent Account Number card. Income Tax Department. PAN: ABCDE1234F.",
    "recipe": "Kerala fish curry: kudampuli, coconut oil, curry leaves, chilli and turmeric.",
    "hi_rent": "यह किरायानामा मकान मालिक और किरायेदार के बीच है। मासिक किराया 12,000 रुपये है।",
    "ml_land": "ഭൂമി നികുതി രസീത്. വില്ലേജ് ഓഫീസ്, തൃശ്ശൂർ. നികുതി തുക 450 രൂപ അടച്ചു.",
}


@pytest.fixture(scope="module")
def model():
    return embedder.OnnxEmbedder(MODEL, threads=2)


def best(model, query):
    names = list(DOCS)
    d = model.embed([DOCS[n] for n in names], kind="passage")
    q = model.embed([query], kind="query")[0]
    scores = d @ q
    return names[int(np.argmax(scores))], float(scores.max())


def test_vectors_are_unit_length(model):
    v = model.embed(["hello", "नमस्ते"], kind="passage")
    assert v.shape == (2, 384)
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-3)


@pytest.mark.parametrize("query,expected", [
    ("rent agreement my landlord sent", "rent"),
    ("document with my PAN number", "pan"),
    ("how to cook fish", "recipe"),
    ("किराया समझौता", "hi_rent"),
    ("ഭൂനികുതി രസീത്", "ml_land"),
])
def test_finds_by_meaning_across_languages(model, query, expected):
    name, score = best(model, query)
    assert name == expected
    assert score >= MEANING_FLOOR[model.model_id]
