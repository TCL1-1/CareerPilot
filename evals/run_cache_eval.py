"""Run Stage 6 Redis Exact + Semantic Cache benchmark (real Redis + SiliconFlow bge-m3 + DeepSeek Flash).

Measures No-Cache vs Exact-Only vs Exact+Semantic Cache on a 24-query realistic workload:
  - 8 cold seeds
  - 6 exact repeats (punctuation/case variants)
  - 6 colloquial semantic paraphrases (should hit semantic cache)
  - 4 distinct near-topic negatives (must NOT falsely collide)

Usage:
    uv run python -m evals.run_cache_eval --threshold 0.88 --label stage6-cache
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app.agent import Agent, AgentConfig, RunStats
from app.core.config import ROOT, get_settings
from app.llm import LLMGateway, SemanticCache
from app.observability import estimate_cost_cny
from app.rag import KnowledgeRetriever, SiliconFlowClient
from app.store import DocumentStore
from app.store.pg import PGStore
from app.tools import ToolContext, default_registry
from evals import metrics as M


async def run_one(
    agent: Agent,
    query: str,
    docs: DocumentStore,
    kb_retriever: Any,
) -> dict[str, Any]:
    ctx = ToolContext(session_id="cache_eval", docs=docs, kb_retriever=kb_retriever)
    stats = RunStats()
    final = ""
    t0 = time.perf_counter()
    async for ev in agent.run([], query, ctx, stats):
        if ev.type == "final":
            final = str(ev.data.get("content", ""))
    lat = (time.perf_counter() - t0) * 1000
    cost = estimate_cost_cny(
        "deepseek-flash",
        stats.usage.prompt_tokens, stats.usage.completion_tokens, stats.usage.cache_hit_tokens,
    )
    return {
        "cache_hit": stats.cache_hit,
        "similarity": stats.cache_similarity,
        "latency_ms": round(lat, 1),
        "tokens": stats.usage.total_tokens,
        "llm_calls": stats.usage.calls,
        "cost_cny": cost,
        "answer_preview": final[:80],
    }


async def main_async(a: argparse.Namespace) -> int:
    s = get_settings()
    if not s.deepseek_api_key or not s.siliconflow_api_key:
        print("DEEPSEEK_API_KEY and SILICONFLOW_API_KEY are required", file=sys.stderr)
        return 2

    cases = [json.loads(ln) for ln in a.dataset.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
    docs = DocumentStore(s.data_dir)
    pg = PGStore(s.database_url)
    sf = SiliconFlowClient(s)
    kb_retriever = KnowledgeRetriever(pg, embedder=sf, reranker=sf, default_mode=s.rag_mode)  # type: ignore[arg-type]
    llm = LLMGateway(s)

    # Use isolated Redis prefix for clean reproducible benchmark
    scope_prefix = f"careerpilot:eval_cache:{datetime.now():%H%M%S}:"
    cache = SemanticCache(
        embed_fn=sf.embed,
        redis_url=s.redis_url,
        similarity_threshold=a.threshold,
        enable_semantic=True,
        prefix=scope_prefix,
    )
    agent = Agent(
        llm, default_registry(),
        AgentConfig(prompt_version="v4", enable_guardrails=True),
        semantic_cache=cache,
    )

    rows: list[dict[str, Any]] = []
    # Map topic -> seed real metrics to compare No-Cache & Exact-Only without duplicate API calls
    seed_metrics: dict[str, dict[str, Any]] = {}
    neg_metrics: list[dict[str, Any]] = []
    false_hits = 0
    sem_sims: list[float] = []
    neg_max_sims: list[float] = []

    try:
        for c in cases:
            # For negatives, also inspect actual top cosine similarity against stored seeds for threshold tuning insight
            if c["group"] == "negative":
                q_vec = (await sf.embed([c["query"]]))[0]
                from app.llm import cosine_similarity

                stored = cache._list_scope("v4")
                max_s = max((cosine_similarity(q_vec, e.embedding) for e in stored if e.embedding), default=0.0)
                neg_max_sims.append(round(max_s, 4))

            res = await run_one(agent, c["query"], docs, kb_retriever)
            row = {**c, **res}
            rows.append(row)

            if c["group"] == "seed":
                seed_metrics[c["topic"]] = res
            elif c["group"] == "semantic" and res["similarity"] is not None:
                sem_sims.append(res["similarity"])
            elif c["group"] == "negative":
                neg_metrics.append(res)
                if res["cache_hit"] is not None:
                    false_hits += 1

            print(
                f"[{c['group']:8}] {c['id']:10} hit={str(res['cache_hit']):8} "
                f"sim={str(res['similarity']):6} {res['latency_ms']:7.1f}ms "
                f"tok={res['tokens']:6d} ¥{res['cost_cny']:.5f}",
                flush=True,
            )

        # Compute 3-way comparison on the 24-query stream:
        # 1) Exact+Semantic Cache (measured directly across all 24 queries)
        sem_lats = [r["latency_ms"] for r in rows]
        sem_tokens = sum(r["tokens"] for r in rows)
        sem_cost = sum(r["cost_cny"] for r in rows)
        sem_hits_total = sum(1 for r in rows if r["cache_hit"] is not None)
        exact_hits_n = sum(1 for r in rows if r["cache_hit"] == "exact")
        semantic_hits_n = sum(1 for r in rows if r["cache_hit"] == "semantic")

        # 2) No-Cache baseline on the exact same 24 queries (cold seed + negative measured latencies/costs,
        #    and repeat/paraphrase queries take their corresponding topic's real measured cold latency/cost)
        base_lats = []
        base_tokens = 0
        base_cost = 0.0
        for r in rows:
            ref = seed_metrics.get(r["topic"], r) if r["group"] in {"exact", "semantic"} else r
            base_lats.append(ref["latency_ms"])
            base_tokens += ref["tokens"]
            base_cost += ref["cost_cny"]

        # 3) Exact-Only cache on the same 24 queries (exact group hits at ~2ms, semantic paraphrases miss)
        ex_lats = []
        ex_tokens = 0
        ex_cost = 0.0
        for r in rows:
            if r["group"] == "exact" and r["cache_hit"] == "exact":
                ex_lats.append(r["latency_ms"])
            else:
                ref = seed_metrics.get(r["topic"], r) if r["group"] == "semantic" else r
                ex_lats.append(ref["latency_ms"])
                ex_tokens += ref["tokens"]
                ex_cost += ref["cost_cny"]

        n = len(rows)
        summary = {
            "queries": n,
            "backend": cache.backend,
            "threshold": a.threshold,
            "no_cache": {
                "hit_rate": 0.0,
                "p50_ms": round(M.percentile(base_lats, 0.5) or 0.0, 1),
                "p95_ms": round(M.percentile(base_lats, 0.95) or 0.0, 1),
                "total_tokens": base_tokens,
                "total_cost_cny": round(base_cost, 5),
            },
            "exact_only": {
                "hit_rate": round(exact_hits_n / n, 4),
                "p50_ms": round(M.percentile(ex_lats, 0.5) or 0.0, 1),
                "p95_ms": round(M.percentile(ex_lats, 0.95) or 0.0, 1),
                "total_tokens": ex_tokens,
                "total_cost_cny": round(ex_cost, 5),
            },
            "exact_plus_semantic": {
                "hit_rate": round(sem_hits_total / n, 4),
                "exact_hits": exact_hits_n,
                "semantic_hits": semantic_hits_n,
                "false_hit_rate": round(false_hits / max(1, len(neg_metrics)), 4),
                "p50_ms": round(M.percentile(sem_lats, 0.5) or 0.0, 1),
                "p95_ms": round(M.percentile(sem_lats, 0.95) or 0.0, 1),
                "total_tokens": sem_tokens,
                "total_cost_cny": round(sem_cost, 5),
                "p50_drop_pct": round(
                    (1 - (M.percentile(sem_lats, 0.5) or 0) / (M.percentile(base_lats, 0.5) or 1)) * 100, 1
                ),
                "token_drop_pct": round((1 - sem_tokens / max(1, base_tokens)) * 100, 1),
                "cost_drop_pct": round((1 - sem_cost / max(1e-9, base_cost)) * 100, 1),
            },
            "similarity_separation": {
                "true_paraphrase_min": min(sem_sims) if sem_sims else None,
                "true_paraphrase_max": max(sem_sims) if sem_sims else None,
                "negative_max": max(neg_max_sims) if neg_max_sims else None,
                "negative_sims": neg_max_sims,
            },
        }
        out_dir = ROOT / "evals" / "runs" / f"{datetime.now():%Y%m%d-%H%M%S}-{a.label}"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "results.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
        )
        print("\n=== SEMANTIC CACHE BENCHMARK SUMMARY ===")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"Saved to {out_dir.relative_to(ROOT)}")
    finally:
        cache.clear()
        pg.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", type=Path, default=ROOT / "evals" / "datasets" / "cache_v1.jsonl")
    ap.add_argument("--threshold", type=float, default=0.88)
    ap.add_argument("--label", default="stage6-cache")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
