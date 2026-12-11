"""Two-tier Exact + Semantic response cache backed by Redis (with in-memory fallback).

Architecture (ADR-0003 compliant):
  - Lives in ``app.llm`` and accepts an injected async ``embed_fn`` so ``app.llm`` never imports ``app.rag``.
  - Tier 1 (Exact): normalized query SHA-256 lookup (O(1), <2ms, zero embedding cost).
  - Tier 2 (Semantic): cosine similarity over cached query embeddings (hits when sim >= threshold).
  - Safety boundary: only caches stateless, single-turn, read-only answers (never personal/mutating turns).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

log = logging.getLogger(__name__)

EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]

CACHEABLE_TOOLS = frozenset({"search_knowledge", "get_job", "present_job_profile"})
STATEFUL_QUERY_RE = re.compile(
    r"(我的简历|r\d{3}|u_[a-f0-9]+|投递|提醒|面试中|已投递|待投递|模拟面试|改写|优化.*简历|匹配度|入库|保存.*JD|偏好|期望城市)",
    re.IGNORECASE,
)


def normalize_query(text: str) -> str:
    s = re.sub(r"\s+", " ", text.strip().lower())
    return s.rstrip("？?。！!.,，;；")


def _query_hash(text: str) -> str:
    return hashlib.sha256(normalize_query(text).encode("utf-8")).hexdigest()[:24]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def is_query_cacheable(
    user_message: str,
    *,
    history_len: int = 0,
    has_user_facts: bool = False,
) -> bool:
    """Fast pre-check before cache lookup: only standalone, non-personal queries are cacheable."""
    if history_len > 0 or has_user_facts:
        return False
    if len(user_message.strip()) < 3 or len(user_message) > 500:
        return False
    return not bool(STATEFUL_QUERY_RE.search(user_message))


def are_tools_cacheable(tool_names: list[str]) -> bool:
    """Only store answers that used zero tools or read-only stateless knowledge/JD tools."""
    return all(t in CACHEABLE_TOOLS for t in tool_names)


@dataclass
class CacheEntry:
    query: str
    answer: str
    outputs: list[dict[str, Any]] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    embedding: list[float] | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_cny: float = 0.0
    created_at: float = field(default_factory=time.time)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> CacheEntry:
        return cls(**json.loads(raw))


@dataclass
class CacheHit:
    kind: Literal["exact", "semantic"]
    similarity: float
    entry: CacheEntry
    lookup_ms: float = 0.0


@dataclass
class CacheStats:
    exact_hits: int = 0
    semantic_hits: int = 0
    misses: int = 0
    stores: int = 0
    saved_tokens: int = 0
    saved_cost_cny: float = 0.0

    @property
    def total_lookups(self) -> int:
        return self.exact_hits + self.semantic_hits + self.misses

    @property
    def hit_rate(self) -> float:
        return (self.exact_hits + self.semantic_hits) / self.total_lookups if self.total_lookups else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "exact_hits": self.exact_hits,
            "semantic_hits": self.semantic_hits,
            "misses": self.misses,
            "stores": self.stores,
            "total_lookups": self.total_lookups,
            "hit_rate": round(self.hit_rate, 4),
            "saved_tokens": self.saved_tokens,
            "saved_cost_cny": round(self.saved_cost_cny, 5),
        }


class SemanticCache:
    """Two-tier Exact + Semantic cache (Redis-backed with automatic in-memory fallback)."""

    def __init__(
        self,
        *,
        embed_fn: EmbedFn | None = None,
        redis_url: str = "",
        similarity_threshold: float = 0.88,
        ttl_s: int = 86400,
        max_entries: int = 300,
        enable_semantic: bool = True,
        prefix: str = "careerpilot:cache:",
    ):
        self.embed_fn = embed_fn
        self.similarity_threshold = similarity_threshold
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self.enable_semantic = enable_semantic
        self.prefix = prefix
        self.stats = CacheStats()
        self._redis: Any = None
        if redis_url:
            try:
                import redis

                client = redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2)
                client.ping()
                self._redis = client
            except Exception as e:  # noqa: BLE001
                log.warning("SemanticCache Redis unavailable (%s); using in-memory store", e)
                self._redis = None
        # In-memory fallback: scope -> {hash -> CacheEntry}
        self._mem: dict[str, dict[str, CacheEntry]] = {}

    @property
    def backend(self) -> str:
        return "redis" if self._redis is not None else "memory"

    def _exact_key(self, scope: str, qhash: str) -> str:
        return f"{self.prefix}exact:{scope}:{qhash}"

    def _sem_key(self, scope: str) -> str:
        return f"{self.prefix}sem:{scope}"

    def clear(self, scope: str | None = None) -> None:
        if self._redis is not None:
            pattern = f"{self.prefix}*:{scope}*" if scope else f"{self.prefix}*"
            keys = list(self._redis.scan_iter(match=pattern))
            if keys:
                self._redis.delete(*keys)
        if scope:
            self._mem.pop(scope, None)
        else:
            self._mem.clear()

    def _get_exact(self, scope: str, qhash: str) -> CacheEntry | None:
        if self._redis is not None:
            raw = self._redis.get(self._exact_key(scope, qhash))
            return CacheEntry.from_json(raw) if raw else None
        entry = self._mem.get(scope, {}).get(qhash)
        if entry is not None and (time.time() - entry.created_at) > self.ttl_s:
            self._mem[scope].pop(qhash, None)
            return None
        return entry

    def _list_scope(self, scope: str) -> list[CacheEntry]:
        now = time.time()
        if self._redis is not None:
            raw_map = self._redis.hgetall(self._sem_key(scope))
            entries = []
            for raw in raw_map.values():
                try:
                    e = CacheEntry.from_json(raw)
                    if now - e.created_at <= self.ttl_s:
                        entries.append(e)
                except Exception:  # noqa: BLE001
                    continue
            return entries
        bucket = self._mem.get(scope, {})
        return [e for e in bucket.values() if now - e.created_at <= self.ttl_s]

    async def lookup(self, query: str, *, scope: str = "default") -> CacheHit | None:
        t0 = time.perf_counter()
        qhash = _query_hash(query)

        # Tier 1: Exact normalized match (O(1), zero embedding call)
        exact = self._get_exact(scope, qhash)
        if exact is not None:
            self.stats.exact_hits += 1
            self.stats.saved_tokens += exact.prompt_tokens + exact.completion_tokens
            self.stats.saved_cost_cny += exact.cost_cny
            return CacheHit("exact", 1.0, exact, round((time.perf_counter() - t0) * 1000, 1))

        # Tier 2: Semantic similarity match via embedding cosine similarity
        if self.enable_semantic and self.embed_fn is not None:
            candidates = [e for e in self._list_scope(scope) if e.embedding]
            if candidates:
                try:
                    q_vec = (await self.embed_fn([normalize_query(query)]))[0]
                except Exception as e:  # noqa: BLE001
                    log.warning("SemanticCache embed lookup failed: %s", e)
                    q_vec = None
                if q_vec:
                    best_sim = -1.0
                    best_entry: CacheEntry | None = None
                    for cand in candidates:
                        assert cand.embedding is not None
                        sim = cosine_similarity(q_vec, cand.embedding)
                        if sim > best_sim:
                            best_sim = sim
                            best_entry = cand
                    if best_entry is not None and best_sim >= self.similarity_threshold:
                        self.stats.semantic_hits += 1
                        self.stats.saved_tokens += best_entry.prompt_tokens + best_entry.completion_tokens
                        self.stats.saved_cost_cny += best_entry.cost_cny
                        return CacheHit(
                            "semantic", round(best_sim, 4), best_entry, round((time.perf_counter() - t0) * 1000, 1)
                        )

        self.stats.misses += 1
        return None

    async def store(
        self,
        query: str,
        answer: str,
        *,
        scope: str = "default",
        outputs: list[dict[str, Any]] | None = None,
        tools_used: list[str] | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cost_cny: float = 0.0,
    ) -> bool:
        if not answer.strip():
            return False
        if tools_used and not are_tools_cacheable(tools_used):
            return False

        emb: list[float] | None = None
        if self.enable_semantic and self.embed_fn is not None:
            try:
                emb = (await self.embed_fn([normalize_query(query)]))[0]
            except Exception as e:  # noqa: BLE001
                log.warning("SemanticCache embed store failed: %s", e)

        entry = CacheEntry(
            query=query,
            answer=answer,
            outputs=list(outputs or []),
            tools_used=list(tools_used or []),
            embedding=emb,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_cny=cost_cny,
        )
        qhash = _query_hash(query)
        payload = entry.to_json()

        if self._redis is not None:
            self._redis.setex(self._exact_key(scope, qhash), self.ttl_s, payload)
            if emb is not None:
                sem_k = self._sem_key(scope)
                self._redis.hset(sem_k, qhash, payload)
                self._redis.expire(sem_k, self.ttl_s)
                if self._redis.hlen(sem_k) > self.max_entries:
                    # Evict oldest entry when over capacity
                    all_raw = self._redis.hgetall(sem_k)
                    oldest = min(all_raw.items(), key=lambda kv: json.loads(kv[1]).get("created_at", 0.0))
                    self._redis.hdel(sem_k, oldest[0])
        else:
            bucket = self._mem.setdefault(scope, {})
            bucket[qhash] = entry
            if len(bucket) > self.max_entries:
                oldest_k = min(bucket, key=lambda k: bucket[k].created_at)
                bucket.pop(oldest_k, None)

        self.stats.stores += 1
        return True
