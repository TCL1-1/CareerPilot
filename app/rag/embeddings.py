"""SiliconFlow Embedding (BAAI/bge-m3) and Rerank (BAAI/bge-reranker-v2-m3) clients."""
from __future__ import annotations

import asyncio
import logging
from typing import Protocol

import httpx

from app.core.config import Settings

log = logging.getLogger(__name__)


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    async def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]: ...


class SiliconFlowClient:
    """Async client for SiliconFlow's OpenAI-compatible embeddings and /rerank endpoints."""

    def __init__(self, settings: Settings, batch_size: int = 24, max_retries: int = 3):
        self.api_key = settings.siliconflow_api_key
        self.base_url = settings.siliconflow_base_url.rstrip("/")
        self.embedding_model = settings.embedding_model
        self.rerank_model = settings.rerank_model
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.timeout = settings.llm_timeout_s

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise RuntimeError("SILICONFLOW_API_KEY is not set")
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    async def _post_json(self, path: str, payload: dict) -> dict:
        url = f"{self.base_url}/{path.lstrip('/')}"
        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.post(url, headers=self._headers(), json=payload)
                    if resp.status_code in {429, 500, 502, 503, 504}:
                        raise httpx.HTTPStatusError(f"retryable {resp.status_code}", request=resp.request,
                                                    response=resp)
                    resp.raise_for_status()
                    return resp.json()
                except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as e:
                    last_err = e
                    if isinstance(e, httpx.HTTPStatusError) and e.response.status_code not in {429, 500, 502, 503, 504}:
                        raise
                    if attempt == self.max_retries:
                        break
                    wait = min(8.0, 0.5 * 2 ** attempt)
                    log.warning("SiliconFlow %s attempt %d failed (%s); retrying in %.1fs", path, attempt + 1, e, wait)
                    await asyncio.sleep(wait)
        raise RuntimeError(f"SiliconFlow {path} failed: {last_err}") from last_err

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = [t[:8000] if t else " " for t in texts[i:i + self.batch_size]]
            data = await self._post_json("embeddings", {"model": self.embedding_model, "input": batch,
                                                        "encoding_format": "float"})
            ordered = sorted(data["data"], key=lambda x: x["index"])
            vectors.extend(item["embedding"] for item in ordered)
        return vectors

    async def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        if not documents:
            return []
        top_n = max(1, min(top_n, len(documents)))
        payload = {
            "model": self.rerank_model,
            "query": query,
            "documents": [d[:4000] for d in documents],
            "top_n": top_n,
            "return_documents": False,
        }
        data = await self._post_json("rerank", payload)
        return [(int(r["index"]), float(r["relevance_score"])) for r in data.get("results", [])]
