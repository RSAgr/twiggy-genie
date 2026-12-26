"""Rank eligible dish families. Code outside this module owns all hard filters."""

import hashlib
import json
import logging
import math
import re
import threading
from collections import Counter
from functools import lru_cache

import embeddings

ALIASES = json.loads((embeddings.ROOT / "data/aliases.json").read_text(encoding="utf8"))
FAMILIES = list(ALIASES)
DOCS = [f"{name} {tags}" for name, tags in ALIASES.items()]


def family(name):
    return name.split(" (")[0]


def signature():
    return hashlib.sha256((embeddings.REV + json.dumps(DOCS)).encode()).hexdigest()


def terms(text):
    return re.findall(r"\w+", text.casefold())


COUNTS = [Counter(terms(doc)) for doc in DOCS]
DF = Counter(token for counts in COUNTS for token in counts)
AVG = sum(c.total() for c in COUNTS) / len(COUNTS)
lock = threading.Lock()


def bm25(query):
    scores = {}
    for name, counts in zip(FAMILIES, COUNTS):
        k = 1.2 * (0.25 + 0.75 * counts.total() / AVG)
        value = sum(
            math.log(1 + (len(DOCS) - DF[t] + 0.5) / (DF[t] + 0.5))
            * counts[t]
            * 2.2
            / (counts[t] + k)
            for t in set(terms(query))
            if counts[t]
        )
        if value:
            scores[name] = value
    return scores


@lru_cache(maxsize=1)
def index():
    try:
        import numpy as np

        with np.load(embeddings.MODEL / "vectors.npz", allow_pickle=False) as data:
            vectors = data["vectors"]
            if data["signature"].item() != signature() or vectors.shape != (
                len(DOCS),
                384,
            ):
                raise ValueError("Regenerate stale index with python embeddings.py")
        return embeddings.Encoder(), vectors
    except Exception:
        logging.getLogger(__name__).exception(
            "Indic-E5 unavailable. Using lexical retrieval."
        )
        return None


@lru_cache(maxsize=128)
def semantic(query):
    with lock:
        bundle = index()
        if not bundle:
            return {}
        encoder, vectors = bundle
        try:
            vec = encoder.encode(["query: " + query])[0]
            values = (vectors @ vec).tolist()
            if len(values) != len(FAMILIES) or not all(map(math.isfinite, values)):
                raise ValueError("Invalid encoder output")
            return dict(zip(FAMILIES, values))
        except Exception:  # noqa: BLE001 - ONNX raises provider-specific errors. Avoid logging the user query.
            logging.getLogger(__name__).warning(
                "Indic-E5 inference failed. Using BM25."
            )
            return {}


def relevance(query, eligible):
    if not query or not eligible:
        return {}, "filters"
    lexical = bm25(query)
    # Semantic ranking cannot change the ordering within a single dish family.
    dense = semantic(query) if len(eligible) > 1 and embeddings.enabled() else {}
    # RRF with a small constant for this 46-family index. Equal scores share rank.
    scores = Counter()
    for channel in (lexical, dense):
        previous = None
        for pos, (name, value) in enumerate(
            sorted(
                ((n, v) for n, v in channel.items() if n in eligible),
                key=lambda x: -x[1],
            ),
            1,
        ):
            if value != previous:
                rank = pos
            scores[name] += 1 / (8 + rank)
            previous = value
    return {
        name: round(90 * value, 5) for name, value in scores.items()
    }, "hybrid" if dense else "bm25"


def preferences(orders, restaurants):
    # Recent orders have greater influence. Count a family once per order.
    families = Counter()
    cuisines = Counter()
    for i, order in enumerate(o for o in orders if o.status != "CANCELLED"):
        for name in {family(d.name) for d in order.items}:
            families[name] += 0.8**i
        for cuisine in {restaurants[d.restaurant_id]["cuisine"] for d in order.items}:
            cuisines[cuisine] += 0.8**i
    return families, cuisines
