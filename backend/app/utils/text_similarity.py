"""Description similarity for duplicate detection.

Phase B uses TF-IDF cosine (cheap, no model download). Phase D can swap
`description_similarity` for sentence embeddings without touching callers.
"""
import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

_MIN_WORDS = 30  # too short to compare meaningfully


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)          # strip HTML
    return re.sub(r"\s+", " ", text).strip().lower()


def description_similarity(a: str | None, b: str | None) -> float | None:
    """Cosine similarity in [0, 1], or None if either text is missing/too short."""
    if not a or not b:
        return None
    a, b = _clean(a), _clean(b)
    if len(a.split()) < _MIN_WORDS or len(b.split()) < _MIN_WORDS:
        return None
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
    matrix = vectorizer.fit_transform([a, b])
    return float(cosine_similarity(matrix[0], matrix[1])[0, 0])
