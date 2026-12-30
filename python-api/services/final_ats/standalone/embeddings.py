"""
Sentence embeddings for semantic similarity.

Wraps Sentence Transformers behind a small interface so the rest of the
codebase doesn't care which embedding model is loaded, and so the model
is loaded once (lazily, then cached) rather than on every request.
"""
from __future__ import annotations

from typing import List

import numpy as np

from ..logger import get_logger

logger = get_logger(__name__)


class EmbeddingUnavailableError(Exception):
    """Raised when the embedding model can't be loaded (e.g. no internet
    on first run to download weights). Callers should fall back to the
    TF-IDF baseline in this case."""


def embed_texts(texts: List[str]) -> np.ndarray:
    # The standalone SentenceTransformer truncates at 256 tokens including CLS/SEP.
    # Use the same MiniLM weights locally, without the portal's multi-chunk averaging.
    from ..semantic import local_model
    model = local_model()
    if model is None:
        raise EmbeddingUnavailableError("MiniLM unavailable")
    if not texts:
        return np.zeros((0, 384))
    rows = [[101, *model.tokenizer.encode(t.strip()).ids[1:-1][:254], 102] for t in texts]
    ids = np.zeros((len(rows), max(map(len, rows))), dtype=np.int64)
    for i, row in enumerate(rows):
        ids[i, :len(row)] = row
    mask = (ids != 0).astype(np.int64)
    hidden = model.session.run(None, {"input_ids": ids, "attention_mask": mask,
                                      "token_type_ids": np.zeros_like(ids)})[0]
    vectors = (hidden * mask[..., None].astype(np.float32)).sum(axis=1)
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """Cosine similarity between two 1-D vectors, in [0, 1] after
    clamping (embeddings are normalized so raw cosine is in [-1, 1])."""
    if vec_a.size == 0 or vec_b.size == 0:
        return 0.0
    denom = np.linalg.norm(vec_a) * np.linalg.norm(vec_b)
    if denom == 0:
        return 0.0
    sim = float(np.dot(vec_a, vec_b) / denom)
    return max(0.0, min(1.0, (sim + 1) / 2 if sim < 0 else sim))


def semantic_similarity(text_a: str, text_b: str) -> float:
    """Convenience: embed two texts and return their cosine similarity."""
    embeddings = embed_texts([text_a, text_b])
    if embeddings.shape[0] < 2:
        return 0.0
    return cosine_similarity(embeddings[0], embeddings[1])
