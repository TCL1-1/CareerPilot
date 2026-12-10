"""Hybrid RAG retriever: BM25 + pgvector cosine + RRF fusion + Cross-Encoder Rerank + Query Rewrite."""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from rank_bm25 import BM25Okapi

from app.llm import LLM
from app.rag.chunker import tokenize_zh_en
from app.rag.embeddings import Embedder, Reranker

log = logging.getLogger(__name__)

RetrievalMode = Literal["bm25", "vector", "hybrid", "hybrid_rerank"]


@dataclass
class IndexedChunk:
    chunk_key: str  # "{doc_id}#{chunk_index}"
    doc_id: str
    title: str
    heading: str
    chunk_index: int
    content: str
    embedding: list[float] | None = None


@dataclass
class RetrievedChunk:
    doc_id: str
    title: str
    heading: str
    chunk_index: int
    content: str
    score: float
    mode: str


class ChunkBackend(Protocol):
    def all_chunks(self, strategy: str) -> list[IndexedChunk]: ...
    def vector_search(self, query_vec: list[float], strategy: str, top_k: int) -> list[tuple[IndexedChunk, float]]: ...


def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def rrf_fuse(rankings: list[list[tuple[str, float]]], k: int = 60) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion over multiple ranked lists of (item_key, score)."""
    scores: dict[str, float] = {}
    for ranked in rankings:
        for rank, (key, _) in enumerate(ranked, 1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: -x[1])


class InMemoryChunkBackend:
    """Zero-dependency chunk store for tests and offline evaluation."""

    def __init__(self, chunks_by_strategy: dict[str, list[IndexedChunk]] | None = None):
        self._data: dict[str, list[IndexedChunk]] = chunks_by_strategy or {}

    def set_chunks(self, strategy: str, chunks: list[IndexedChunk]) -> None:
        self._data[strategy] = list(chunks)

    def all_chunks(self, strategy: str) -> list[IndexedChunk]:
        return self._data.get(strategy, [])

    def vector_search(self, query_vec: list[float], strategy: str, top_k: int) -> list[tuple[IndexedChunk, float]]:
        scored = [
            (c, cosine_similarity(query_vec, c.embedding))
            for c in self._data.get(strategy, [])
            if c.embedding is not None
        ]
        scored.sort(key=lambda x: -x[1])
        return scored[:top_k]


_REWRITE_PROMPT = (
    "你是技术搜索查询改写助手。将用户的口语化或模糊问题改写为适合技术面试知识库检索的精炼查询词，"
    "保留关键专有名词并补充 1-3 个核心同义技术术语。只输出改写后的查询文本（不超过 60 字），不要解释。\n\n"
    "原问题：{query}"
)


class QueryRewriter:
    def __init__(self, llm: LLM):
        self.llm = llm

    async def rewrite(self, query: str) -> str:
        try:
            res = await self.llm.chat([{"role": "user", "content": _REWRITE_PROMPT.format(query=query)}],
                                      temperature=0.0)
            rewritten = res.content.strip().splitlines()[0].strip(" \"'“”")
            return rewritten or query
        except Exception as e:  # noqa: BLE001
            log.warning("query rewrite failed, falling back to original query: %s", e)
            return query


class KnowledgeRetriever:
    """Supports ablation across bm25 / vector / hybrid / hybrid_rerank + optional query rewrite."""

    def __init__(
        self,
        backend: ChunkBackend,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        rewriter: QueryRewriter | None = None,
        default_mode: RetrievalMode = "hybrid_rerank",
        default_strategy: str = "markdown",
        query_rewrite: bool = False,
    ):
        self.backend = backend
        self.embedder = embedder
        self.reranker = reranker
        self.rewriter = rewriter
        self.default_mode = default_mode
        self.default_strategy = default_strategy
        self.query_rewrite = query_rewrite
        self._bm25_cache: dict[tuple[str, int], tuple[list[IndexedChunk], BM25Okapi]] = {}

    def invalidate_cache(self) -> None:
        self._bm25_cache.clear()

    def _get_bm25(self, strategy: str) -> tuple[list[IndexedChunk], BM25Okapi | None]:
        chunks = self.backend.all_chunks(strategy)
        if not chunks:
            return [], None
        cache_key = (strategy, len(chunks))
        if cache_key not in self._bm25_cache:
            corpus = [tokenize_zh_en(f"{c.title} {c.heading} {c.content}") for c in chunks]
            self._bm25_cache[cache_key] = (chunks, BM25Okapi(corpus))
        return self._bm25_cache[cache_key]

    def _bm25_search(self, query: str, strategy: str, top_k: int) -> list[tuple[IndexedChunk, float]]:
        chunks, bm25 = self._get_bm25(strategy)
        if not bm25:
            return []
        q_tokens = tokenize_zh_en(query)
        if not q_tokens:
            return []
        scores = bm25.get_scores(q_tokens)
        ranked = sorted(
            ((chunks[i], float(s)) for i, s in enumerate(scores) if s > 0),
            key=lambda x: -x[1],
        )
        return ranked[:top_k]

    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        mode: RetrievalMode | None = None,
        strategy: str | None = None,
        use_rewrite: bool | None = None,
        candidate_k: int = 20,
    ) -> tuple[list[RetrievedChunk], dict[str, Any]]:
        eff_mode: RetrievalMode = mode or self.default_mode
        eff_strategy = strategy or self.default_strategy
        eff_rewrite = self.query_rewrite if use_rewrite is None else use_rewrite

        # Graceful degradation if embedder/reranker not configured
        if eff_mode == "hybrid_rerank" and self.reranker is None:
            eff_mode = "hybrid"
        if eff_mode in {"vector", "hybrid", "hybrid_rerank"} and self.embedder is None:
            eff_mode = "bm25"

        search_query = query
        if eff_rewrite and self.rewriter is not None:
            search_query = await self.rewriter.rewrite(query)

        recall_k = max(candidate_k, top_k * 3)
        by_key: dict[str, IndexedChunk] = {}

        bm25_ranked: list[tuple[str, float]] = []
        if eff_mode in {"bm25", "hybrid", "hybrid_rerank"}:
            for c, s in self._bm25_search(search_query, eff_strategy, recall_k):
                by_key[c.chunk_key] = c
                bm25_ranked.append((c.chunk_key, s))

        vec_ranked: list[tuple[str, float]] = []
        if eff_mode in {"vector", "hybrid", "hybrid_rerank"} and self.embedder is not None:
            q_vec = (await self.embedder.embed([search_query]))[0]
            for c, s in self.backend.vector_search(q_vec, eff_strategy, recall_k):
                by_key[c.chunk_key] = c
                vec_ranked.append((c.chunk_key, s))

        if eff_mode == "bm25":
            merged = bm25_ranked[:top_k]
        elif eff_mode == "vector":
            merged = vec_ranked[:top_k]
        else:
            rankings = [r for r in (bm25_ranked, vec_ranked) if r]
            fused = rrf_fuse(rankings, k=60) if rankings else []
            if eff_mode == "hybrid_rerank" and self.reranker is not None and fused:
                cands = [by_key[k] for k, _ in fused[:candidate_k]]
                reranked = await self.reranker.rerank(query, [c.content for c in cands], top_n=top_k)
                merged = [(cands[idx].chunk_key, score) for idx, score in reranked]
            else:
                merged = fused[:top_k]

        results = [
            RetrievedChunk(
                doc_id=by_key[k].doc_id,
                title=by_key[k].title,
                heading=by_key[k].heading,
                chunk_index=by_key[k].chunk_index,
                content=by_key[k].content,
                score=round(float(s), 4),
                mode=eff_mode,
            )
            for k, s in merged
        ]
        meta = {"mode": eff_mode, "strategy": eff_strategy, "query": query, "search_query": search_query}
        return results, meta
