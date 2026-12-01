"""Sentence embeddings (all-MiniLM-L6-v2 via fastembed / ONNX: no PyTorch needed).

The model (~90 MB) downloads once into STORAGE_DIR/model_cache.
"""
from __future__ import annotations

import logging
from typing import Protocol

import numpy as np

from app.config.settings import settings

log = logging.getLogger(__name__)


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray:
        """L2-normalised float32 vectors, one row per text."""


class EmbeddingUnavailable(RuntimeError):
    pass


class FastEmbedder:
    def __init__(self, model_name: str | None = None):
        self.name = model_name or settings.EMBEDDING_MODEL
        self._model = None

    def _load(self):
        if self._model is None:
            try:
                from fastembed import TextEmbedding
                cache = settings.STORAGE_DIR / "model_cache"
                cache.mkdir(parents=True, exist_ok=True)
                self._model = TextEmbedding(self.name, cache_dir=str(cache))
            except Exception as e:  # offline on first run, unsupported model, ...
                raise EmbeddingUnavailable(f"Could not load {self.name}: {e}") from e
        return self._model

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 384), dtype=np.float32)
        vectors = np.array(list(self._load().embed(texts, batch_size=64)), dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.where(norms == 0, 1, norms)


_default: FastEmbedder | None = None


def default_embedder() -> FastEmbedder:
    global _default
    if _default is None:
        _default = FastEmbedder()
    return _default


def to_bytes(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def from_bytes(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)
