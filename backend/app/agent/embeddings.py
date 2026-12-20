"""Optional embedding client for explicitly configured local catalog indexing."""
from __future__ import annotations

import math

import httpx


class EmbeddingError(Exception):
    pass


def unit_vector(values) -> list[float]:
    if not isinstance(values, list) or not 1 <= len(values) <= 4096:
        raise ValueError("invalid vector dimension")
    if any(type(value) not in (float, int) or not math.isfinite(value) for value in values):
        raise ValueError("invalid vector value")
    magnitude = math.hypot(*values)
    if not math.isfinite(magnitude) or not magnitude:
        raise ValueError("invalid vector magnitude")
    return [value / magnitude for value in values]


class OpenRouterEmbeddings:
    def __init__(self, key: str, model: str, *, transport=None):
        self._key = key
        self.model = model
        self._transport = transport

    def embed(self, inputs: list[str], *, timeout: float) -> list[list[float]]:
        if not 1 <= len(inputs) <= 64 or timeout <= 0:
            raise EmbeddingError("invalid embedding request")
        try:
            with httpx.Client(transport=self._transport, timeout=timeout) as client:
                response = client.post("https://openrouter.ai/api/v1/embeddings",
                    headers={"Authorization": f"Bearer {self._key}"},
                    json={"model": self.model, "input": inputs, "encoding_format": "float"})
                response.raise_for_status()
                data = sorted(response.json()["data"], key=lambda item: item["index"])
            if [item["index"] for item in data] != list(range(len(inputs))):
                raise ValueError("missing embeddings")
            vectors = [unit_vector(item["embedding"]) for item in data]
            if len({len(vector) for vector in vectors}) != 1:
                raise ValueError("inconsistent vector dimensions")
            return vectors
        except (httpx.HTTPError, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise EmbeddingError("embedding provider unavailable") from exc


def configured_embeddings(settings):
    if settings.is_local and settings.openrouter_embedding_model and settings.openrouter_api_key:
        return OpenRouterEmbeddings(settings.openrouter_api_key.get_secret_value(), settings.openrouter_embedding_model)
    return None
