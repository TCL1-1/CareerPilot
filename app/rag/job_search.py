"""Multi-condition metadata pre-filtering + hybrid semantic matching + Rerank for jobs (US-13)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from rank_bm25 import BM25Okapi

from app.rag.chunker import tokenize_zh_en
from app.rag.embeddings import Embedder, Reranker
from app.rag.retriever import RetrievalMode, cosine_similarity, rrf_fuse

JobType = Literal["全职", "实习", "兼职"]


@dataclass
class JobRecord:
    id: str
    title: str
    company: str
    city: str
    job_type: str  # 全职 | 实习 | 兼职
    category: str  # AI/大模型 | 后端 | 前端 | 算法 | 数据 | 测试 | 运维/Infra | 其他
    content: str
    salary_min_k: float | None = None
    salary_max_k: float | None = None
    salary_months: float | None = None
    daily_wage: float | None = None
    education: str | None = None
    min_years: float | None = None
    max_years: float | None = None
    source: str = "seed"
    embedding: list[float] | None = None

    def summary_dict(self, score: float | None = None) -> dict[str, Any]:
        d: dict[str, Any] = {
            "job_id": self.id, "title": self.title, "company": self.company, "city": self.city,
            "job_type": self.job_type, "category": self.category, "salary_min_k": self.salary_min_k,
            "salary_max_k": self.salary_max_k, "salary_months": self.salary_months,
            "daily_wage": self.daily_wage, "education": self.education,
            "min_years": self.min_years, "max_years": self.max_years,
            "snippet": self.content[:320],
        }
        if score is not None:
            d["match_score"] = round(score, 4)
        return d


@dataclass
class JobFilter:
    city: str | None = None
    job_type: str | None = None
    category: str | None = None
    min_salary_k: float | None = None


class JobBackend(Protocol):
    def filter_jobs(self, flt: JobFilter) -> list[JobRecord]: ...
    def vector_search_jobs(
        self, query_vec: list[float], flt: JobFilter, top_k: int
    ) -> list[tuple[JobRecord, float]]: ...


def _matches(job: JobRecord, flt: JobFilter) -> bool:
    if flt.city and flt.city.strip() not in job.city:
        return False
    if flt.job_type and flt.job_type.strip() != job.job_type:
        return False
    if flt.category:
        want = flt.category.strip().lower()
        if want not in job.category.lower() and job.category.lower() not in want:
            return False
    if flt.min_salary_k is not None:
        # Compare against upper bound so "20k-30k" satisfies min_salary_k=25
        top_sal = job.salary_max_k if job.salary_max_k is not None else job.salary_min_k
        if top_sal is None or top_sal < flt.min_salary_k:
            return False
    return True


class InMemoryJobBackend:
    def __init__(self, jobs: list[JobRecord] | None = None):
        self._jobs: dict[str, JobRecord] = {j.id: j for j in (jobs or [])}

    def upsert(self, job: JobRecord) -> None:
        self._jobs[job.id] = job

    def get(self, job_id: str) -> JobRecord | None:
        return self._jobs.get(job_id)

    def filter_jobs(self, flt: JobFilter) -> list[JobRecord]:
        return [j for j in self._jobs.values() if _matches(j, flt)]

    def vector_search_jobs(self, query_vec: list[float], flt: JobFilter, top_k: int) -> list[tuple[JobRecord, float]]:
        cands = [j for j in self._jobs.values() if _matches(j, flt) and j.embedding is not None]
        scored = [(j, cosine_similarity(query_vec, j.embedding)) for j in cands if j.embedding is not None]
        scored.sort(key=lambda x: -x[1])
        return scored[:top_k]


class JobRetriever:
    """Metadata pre-filtering (city / job_type / category / salary) + Hybrid Recall + Rerank."""

    def __init__(
        self,
        backend: JobBackend,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        default_mode: RetrievalMode = "hybrid_rerank",
    ):
        self.backend = backend
        self.embedder = embedder
        self.reranker = reranker
        self.default_mode = default_mode

    async def search(
        self,
        query: str,
        flt: JobFilter | None = None,
        *,
        resume_text: str | None = None,
        top_k: int = 5,
        mode: RetrievalMode | None = None,
        candidate_k: int = 20,
    ) -> tuple[list[tuple[JobRecord, float]], dict[str, Any]]:
        flt = flt or JobFilter()
        eff_mode: RetrievalMode = mode or self.default_mode
        if eff_mode == "hybrid_rerank" and self.reranker is None:
            eff_mode = "hybrid"
        if eff_mode in {"vector", "hybrid", "hybrid_rerank"} and self.embedder is None:
            eff_mode = "bm25"

        filtered = self.backend.filter_jobs(flt)
        if not filtered:
            return [], {"mode": eff_mode, "filtered_count": 0}

        full_query = f"{query}\n\n候选人简历摘要：\n{resume_text[:1800]}" if resume_text else query
        by_id = {j.id: j for j in filtered}
        recall_k = max(candidate_k, top_k * 3)

        bm25_ranked: list[tuple[str, float]] = []
        if eff_mode in {"bm25", "hybrid", "hybrid_rerank"}:
            corpus = [tokenize_zh_en(f"{j.title} {j.company} {j.city} {j.job_type} {j.category} {j.content}")
                      for j in filtered]
            bm25 = BM25Okapi(corpus)
            q_toks = tokenize_zh_en(full_query)
            if q_toks:
                scores = bm25.get_scores(q_toks)
                bm25_ranked = sorted(
                    ((filtered[i].id, float(s)) for i, s in enumerate(scores)),
                    key=lambda x: -x[1],
                )[:recall_k]

        vec_ranked: list[tuple[str, float]] = []
        if eff_mode in {"vector", "hybrid", "hybrid_rerank"} and self.embedder is not None:
            q_vec = (await self.embedder.embed([full_query]))[0]
            for j, s in self.backend.vector_search_jobs(q_vec, flt, recall_k):
                by_id[j.id] = j
                vec_ranked.append((j.id, s))

        if eff_mode == "bm25":
            merged = bm25_ranked[:top_k]
        elif eff_mode == "vector":
            merged = vec_ranked[:top_k]
        else:
            rankings = [r for r in (bm25_ranked, vec_ranked) if r]
            fused = rrf_fuse(rankings, k=60) if rankings else []
            if eff_mode == "hybrid_rerank" and self.reranker is not None and fused:
                cands = [by_id[jid] for jid, _ in fused[:candidate_k]]
                doc_texts = [f"{j.title} | {j.company} | {j.city} | {j.job_type} | {j.category}\n{j.content}"
                             for j in cands]
                reranked = await self.reranker.rerank(full_query, doc_texts, top_n=top_k)
                merged = [(cands[idx].id, score) for idx, score in reranked]
            else:
                merged = fused[:top_k]

        out = [(by_id[jid], float(score)) for jid, score in merged if jid in by_id]
        return out, {"mode": eff_mode, "filtered_count": len(filtered)}
