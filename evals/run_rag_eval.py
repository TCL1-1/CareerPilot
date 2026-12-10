"""Stage-2 RAG & Job Search ablation evaluator.

Compares retrieval strategies on evals/datasets/rag_v1.jsonl (50 queries over 42 KB docs)
and evals/datasets/jobs_v1.jsonl (25 multi-condition queries over 65 jobs):
  - Chunking: fixed vs markdown
  - Retrieval: bm25 (baseline) vs vector vs hybrid (RRF) vs hybrid_rerank vs hybrid_rerank + query_rewrite

Usage:
    uv run python -m evals.run_rag_eval --label stage2-ablation
    uv run python -m evals.run_rag_eval --bm25-only --label stage2-bm25-baseline
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import sys
import time
from datetime import datetime
from typing import Any

from app.core.config import ROOT, get_settings
from app.llm import LLMGateway
from app.rag import (
    InMemoryChunkBackend,
    InMemoryJobBackend,
    JobFilter,
    JobRetriever,
    KnowledgeRetriever,
    QueryRewriter,
    SiliconFlowClient,
    chunk_document,
)
from app.rag.indexer import load_all_jobs, load_kb_documents
from app.rag.retriever import IndexedChunk, RetrievalMode
from app.store import DocumentStore
from evals import metrics as M


def ndcg_at_k(gold: set[str], ranked_doc_ids: list[str], k: int = 5) -> float:
    seen: list[str] = []
    for d in ranked_doc_ids:
        if d not in seen:
            seen.append(d)
    dcg = sum(1.0 / math.log2(i + 2) for i, d in enumerate(seen[:k]) if d in gold)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(min(len(gold), k)))
    return dcg / idcg if idcg else 0.0


def dedup_doc_ids(doc_ids: list[str]) -> list[str]:
    out: list[str] = []
    for d in doc_ids:
        if d not in out:
            out.append(d)
    return out


async def eval_kb_config(
    retriever: KnowledgeRetriever,
    cases: list[dict[str, Any]],
    mode: RetrievalMode,
    strategy: str,
    use_rewrite: bool,
    concurrency: int = 5,
) -> dict[str, Any]:
    sem = asyncio.Semaphore(concurrency)

    async def one(c: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            t0 = time.perf_counter()
            hits, meta = await retriever.search(c["query"], top_k=5, mode=mode, strategy=strategy,
                                                use_rewrite=use_rewrite)
            lat_ms = (time.perf_counter() - t0) * 1000
            ranked = dedup_doc_ids([h.doc_id for h in hits])
            gold = c["gold_docs"]
            r1 = M.retrieval_metrics(gold, ranked, k=1)["recall_at_k"]
            r3 = M.retrieval_metrics(gold, ranked, k=3)["recall_at_k"]
            r5_mrr = M.retrieval_metrics(gold, ranked, k=5)
            ndcg5 = ndcg_at_k(set(gold), ranked, k=5)
            return {
                "id": c["id"], "query_type": c["query_type"], "gold": gold, "ranked": ranked,
                "search_query": meta["search_query"],
                "recall_at_1": r1, "recall_at_3": r3, "recall_at_5": r5_mrr["recall_at_k"],
                "mrr": r5_mrr["mrr"], "ndcg_at_5": ndcg5, "latency_ms": lat_ms,
            }

    rows = await asyncio.gather(*[one(c) for c in cases])
    by_type: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_type.setdefault(r["query_type"], []).append(r)

    return {
        "name": f"{strategy} / {mode}" + (" + rewrite" if use_rewrite else ""),
        "strategy": strategy, "mode": mode, "query_rewrite": use_rewrite,
        "recall_at_1": statistics.mean(r["recall_at_1"] for r in rows),
        "recall_at_3": statistics.mean(r["recall_at_3"] for r in rows),
        "recall_at_5": statistics.mean(r["recall_at_5"] for r in rows),
        "mrr": statistics.mean(r["mrr"] for r in rows),
        "ndcg_at_5": statistics.mean(r["ndcg_at_5"] for r in rows),
        "latency_p50_ms": M.percentile([r["latency_ms"] for r in rows], 0.5),
        "latency_p95_ms": M.percentile([r["latency_ms"] for r in rows], 0.95),
        "by_type": {
            t: {"recall_at_5": statistics.mean(x["recall_at_5"] for x in rs),
                "mrr": statistics.mean(x["mrr"] for x in rs)}
            for t, rs in sorted(by_type.items())
        },
        "rows": rows,
    }


async def eval_jobs_config(
    retriever: JobRetriever,
    docs: DocumentStore,
    cases: list[dict[str, Any]],
    mode: RetrievalMode,
    concurrency: int = 5,
) -> dict[str, Any]:
    sem = asyncio.Semaphore(concurrency)

    async def one(c: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            f = c["filter"]
            flt = JobFilter(city=f.get("city"), job_type=f.get("job_type"),
                            category=f.get("category"), min_salary_k=f.get("min_salary_k"))
            resume_text = docs.resumes[c["resume_id"]].content if c.get("resume_id") else None
            t0 = time.perf_counter()
            hits, _ = await retriever.search(c["query"], flt, resume_text=resume_text, top_k=5, mode=mode)
            lat_ms = (time.perf_counter() - t0) * 1000
            ranked = [j.id for j, _ in hits]
            gold = set(c["expected_top_ids"])

            # Verify every returned job strictly respects the metadata filter
            filter_ok = all(
                (not flt.city or flt.city in j.city)
                and (not flt.job_type or flt.job_type == j.job_type)
                and (not flt.category or flt.category.lower() in j.category.lower())
                and (flt.min_salary_k is None or (j.salary_max_k or j.salary_min_k or 0) >= flt.min_salary_k)
                for j, _ in hits
            )
            hit1 = 1.0 if ranked and ranked[0] in gold else 0.0
            hit3 = 1.0 if any(d in gold for d in ranked[:3]) else 0.0
            m = M.retrieval_metrics(list(gold), ranked, k=5)
            return {
                "id": c["id"], "ranked": ranked, "gold": list(gold), "filter_ok": filter_ok,
                "hit_at_1": hit1, "hit_at_3": hit3, "recall_at_5": m["recall_at_k"], "mrr": m["mrr"],
                "latency_ms": lat_ms,
            }

    rows = await asyncio.gather(*[one(c) for c in cases])
    return {
        "mode": mode,
        "filter_accuracy": statistics.mean(1.0 if r["filter_ok"] else 0.0 for r in rows),
        "hit_at_1": statistics.mean(r["hit_at_1"] for r in rows),
        "hit_at_3": statistics.mean(r["hit_at_3"] for r in rows),
        "recall_at_5": statistics.mean(r["recall_at_5"] for r in rows),
        "mrr": statistics.mean(r["mrr"] for r in rows),
        "latency_p50_ms": M.percentile([r["latency_ms"] for r in rows], 0.5),
        "rows": rows,
    }


def render_report(
    kb_results: list[dict[str, Any]],
    job_results: list[dict[str, Any]],
    n_kb_cases: int,
    n_job_cases: int,
) -> str:
    lines = [
        "# Stage-2 RAG & Job Search Ablation", "",
        f"## 1. 知识库检索（rag_v1.jsonl，{n_kb_cases} 条 / 42 篇文档）", "",
        "| 配置 | Recall@1 | Recall@3 | Recall@5 | MRR | NDCG@5 | semantic R@5 | exact R@5 | confuser R@5 | P50 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in kb_results:
        bt = r["by_type"]
        lines.append(
            f"| {r['name']} | {r['recall_at_1']*100:.1f}% | {r['recall_at_3']*100:.1f}% | "
            f"**{r['recall_at_5']*100:.1f}%** | **{r['mrr']:.3f}** | {r['ndcg_at_5']:.3f} | "
            f"{bt['semantic']['recall_at_5']*100:.1f}% | {bt['exact']['recall_at_5']*100:.1f}% | "
            f"{bt['confuser']['recall_at_5']*100:.1f}% | {r['latency_p50_ms']:.0f} |"
        )
    lines += [
        "", f"## 2. 岗位多条件过滤 + 语义匹配（jobs_v1.jsonl，{n_job_cases} 条 / 65 个岗位）", "",
        "| 模式 | 条件过滤准确率 | Hit@1 | Hit@3 | Recall@5 | MRR | P50 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in job_results:
        lines.append(
            f"| `{r['mode']}` | {r['filter_accuracy']*100:.1f}% | {r['hit_at_1']*100:.1f}% | "
            f"{r['hit_at_3']*100:.1f}% | {r['recall_at_5']*100:.1f}% | {r['mrr']:.3f} | {r['latency_p50_ms']:.0f} |"
        )
    return "\n".join(lines)


async def main_async(a: argparse.Namespace) -> int:
    s = get_settings()
    docs = DocumentStore(s.data_dir)
    kb_path = ROOT / "evals/datasets/rag_v1.jsonl"
    job_path = ROOT / "evals/datasets/jobs_v1.jsonl"
    kb_cases = [json.loads(ln) for ln in kb_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    job_cases = [json.loads(ln) for ln in job_path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    pg = None
    if s.database_url and not a.in_memory:
        from app.store.pg import PGStore
        pg = PGStore(s.database_url)

    sf = None if a.bm25_only else (SiliconFlowClient(s) if s.siliconflow_api_key else None)
    if not a.bm25_only and sf is None:
        print("SILICONFLOW_API_KEY is not set; pass --bm25-only for keyword baseline.", file=sys.stderr)
        return 2

    if pg is not None:
        kb_backend, job_backend = pg, pg
    else:
        kb_docs = load_kb_documents([s.data_dir / "kb", s.kb_dir])
        by_strat: dict[str, list[IndexedChunk]] = {}
        for strat in ("fixed", "markdown"):
            chunks = [
                IndexedChunk(f"{d.id}#{c.chunk_index}", d.id, d.title, c.heading, c.chunk_index, c.content)
                for d in kb_docs for c in chunk_document(d.id, d.title, d.content, strategy=strat)
            ]
            if sf:
                vecs = await sf.embed([c.content for c in chunks])
                for c, v in zip(chunks, vecs, strict=True):
                    c.embedding = v
            by_strat[strat] = chunks
        kb_backend = InMemoryChunkBackend(by_strat)

        jobs = load_all_jobs(s.data_dir / "jobs", s.seed_jobs_path)
        if sf:
            texts = [f"{j.title} | {j.company} | {j.city} | {j.job_type} | {j.category}\n{j.content}" for j in jobs]
            vecs = await sf.embed(texts)
            for j, v in zip(jobs, vecs, strict=True):
                j.embedding = v
        job_backend = InMemoryJobBackend(jobs)

    rewriter = QueryRewriter(LLMGateway(s)) if (not a.bm25_only and s.deepseek_api_key) else None
    kb_ret = KnowledgeRetriever(kb_backend, embedder=sf, reranker=sf, rewriter=rewriter)
    job_ret = JobRetriever(job_backend, embedder=sf, reranker=sf)

    kb_matrix: list[tuple[str, RetrievalMode, bool]] = (
        [("fixed", "bm25", False), ("markdown", "bm25", False)]
        if a.bm25_only
        else [
            ("fixed", "bm25", False),
            ("markdown", "bm25", False),
            ("markdown", "vector", False),
            ("markdown", "hybrid", False),
            ("markdown", "hybrid_rerank", False),
            *( [("markdown", "hybrid_rerank", True)] if rewriter else [] ),
        ]
    )
    job_modes: list[RetrievalMode] = ["bm25"] if a.bm25_only else ["bm25", "vector", "hybrid", "hybrid_rerank"]

    kb_results = []
    for strat, mode, rw in kb_matrix:
        print(f"Running KB eval: {strat} / {mode} (rewrite={rw}) ...", flush=True)
        kb_results.append(await eval_kb_config(kb_ret, kb_cases, mode, strat, rw, a.concurrency))

    job_results = []
    for mode in job_modes:
        print(f"Running Job eval: {mode} ...", flush=True)
        job_results.append(await eval_jobs_config(job_ret, docs, job_cases, mode, a.concurrency))

    out_dir = ROOT / "evals" / "runs" / f"{datetime.now():%Y%m%d-%H%M%S}-{a.label}"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = render_report(kb_results, job_results, len(kb_cases), len(job_cases))
    (out_dir / "summary.md").write_text(md, encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps({"kb": kb_results, "jobs": job_results},
                                                     ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + md + f"\n\nSaved to {out_dir.relative_to(ROOT)}")
    if pg:
        pg.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="stage2-rag")
    ap.add_argument("--bm25-only", action="store_true")
    ap.add_argument("--in-memory", action="store_true", help="evaluate without PostgreSQL")
    ap.add_argument("--concurrency", type=int, default=4)
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
