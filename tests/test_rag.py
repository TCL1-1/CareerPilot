from __future__ import annotations

import io

import docx
import pytest
from fastapi.testclient import TestClient

import app.api.main as main
from app.rag import (
    IndexedChunk,
    InMemoryChunkBackend,
    InMemoryJobBackend,
    JobFilter,
    JobRecord,
    JobRetriever,
    KnowledgeRetriever,
    chunk_fixed,
    chunk_markdown,
    infer_job_fields,
    mask_pii,
    parse_document,
    rrf_fuse,
)
from app.tools import default_registry


class FakeEmbedder:
    """Maps keywords to orthogonal unit-ish directions for deterministic vector tests."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            low = t.lower()
            out.append([
                1.0 if ("redis" in low or "缓存" in low or "打崩" in low) else 0.0,
                1.0 if ("pgvector" in low or "向量" in low or "hnsw" in low) else 0.0,
                1.0 if ("vue" in low or "前端" in low) else 0.0,
                0.1,
            ])
        return out


class FakeReranker:
    """Boosts chunks containing 'HNSW' or '实习' to verify reranker re-orders candidates."""

    async def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        scored = []
        for i, d in enumerate(documents):
            bonus = 0.9 if ("HNSW" in d or "实习" in d) else 0.2
            scored.append((i, bonus - i * 0.01))
        scored.sort(key=lambda x: -x[1])
        return scored[:top_n]


def test_parse_document_and_pii_mask():
    buf = io.BytesIO()
    d = docx.Document()
    d.add_paragraph("# 测试简历")
    d.add_paragraph("电话：138-1234-5678，邮箱：alice@example.com")
    d.save(buf)

    text = parse_document("cv.docx", buf.getvalue())
    assert "测试简历" in text and "138-1234-5678" in text

    masked = mask_pii(text)
    assert "138****5678" in masked and "a***@example.com" in masked
    assert "1234" not in masked

    with pytest.raises(ValueError, match="不支持"):
        parse_document("a.exe", b"123")


def test_infer_job_fields():
    jd = (
        "【AI Agent 研发实习生】\n公司：星河智能\n"
        "地点：杭州 | 350元/天 | 本科及以上 | 每周到岗4天\n要求：Python、FastAPI、RAG"
    )
    info = infer_job_fields(jd)
    assert info["city"] == "杭州"
    assert info["job_type"] == "实习"
    assert info["category"] == "AI/大模型"
    assert info["daily_wage"] == 350.0
    assert info["education"] == "本科"

    # Title takes precedence over body keywords (e.g. "diff 算法" inside a Frontend JD)
    fe = infer_job_fields("# 高级前端开发工程师（Vue）\n地点：上海\n要求：深入理解 Vue 响应式与 diff 算法")
    assert fe["category"] == "前端"
    algo = infer_job_fields("# 大模型算法实习生\n地点：深圳 | 400元/天\n要求：PyTorch LoRA")
    assert algo["category"] == "算法" and algo["job_type"] == "实习"


def test_chunk_strategies():
    md = "# Redis\n\n## RDB\n快照备份。\n\n## AOF\n记录写命令。" + (" 细节内容" * 80)
    mc = chunk_markdown("k1", "Redis", md, max_chars=200, overlap=30)
    fc = chunk_fixed("k1", "Redis", md, chunk_size=200, overlap=30)
    assert len(mc) >= 2 and len(fc) >= 2
    assert mc[0].content.startswith("【Redis > RDB】")
    assert any("【Redis > AOF】" in c.content for c in mc)


def test_rrf_fuse():
    fused = rrf_fuse([[("a", 10), ("b", 5)], [("b", 0.9), ("c", 0.8)]], k=60)
    assert fused[0][0] == "b"  # top-2 in both beats top-1 in only one


async def test_knowledge_retriever_modes():
    emb = FakeEmbedder()
    raw = [
        ("k1", "Redis 缓存雪崩", "缓存雪崩", "大量 key 同时过期导致流量压垮数据库"),
        ("k2", "pgvector 索引", "HNSW", "PostgreSQL pgvector 支持 IVFFlat 和 HNSW 向量索引"),
        ("k3", "Vue3 响应式", "Proxy", "Vue3 使用 Proxy 实现前端响应式系统"),
    ]
    vecs = await emb.embed([x[3] for x in raw])
    chunks = [
        IndexedChunk(f"{did}#0", did, title, hd, 0, body, vec)
        for (did, title, hd, body), vec in zip(raw, vecs, strict=True)
    ]
    ret = KnowledgeRetriever(InMemoryChunkBackend({"markdown": chunks}), embedder=emb, reranker=FakeReranker())

    # Semantic query with zero keyword overlap: BM25 misses, Vector hits k1
    bm25_hits, _ = await ret.search("打崩", top_k=3, mode="bm25")
    vec_hits, _ = await ret.search("打崩", top_k=3, mode="vector")
    assert not bm25_hits
    assert vec_hits[0].doc_id == "k1"

    # Hybrid + Rerank brings HNSW doc to #1
    rr_hits, meta = await ret.search("向量索引", top_k=3, mode="hybrid_rerank")
    assert meta["mode"] == "hybrid_rerank"
    assert rr_hits[0].doc_id == "k2"


async def test_job_retriever_pre_filtering_and_tools(ctx):
    emb = FakeEmbedder()
    jobs = [
        JobRecord("j1", "AI Agent 实习生", "云栖", "杭州", "实习", "AI/大模型", "Python RAG pgvector", daily_wage=350),
        JobRecord(
            "j2", "AI 工程师", "智谱", "北京", "全职", "AI/大模型", "Python RAG",
            salary_min_k=30, salary_max_k=45,
        ),
        JobRecord("j3", "Vue3 前端实习生", "墨鱼", "杭州", "实习", "前端", "Vue3 TypeScript", daily_wage=240),
    ]
    vecs = await emb.embed([j.content for j in jobs])
    for j, v in zip(jobs, vecs, strict=True):
        j.embedding = v

    store = InMemoryJobBackend(jobs)
    ret = JobRetriever(store, embedder=emb, reranker=FakeReranker())
    hits, meta = await ret.search("RAG", JobFilter(city="杭州", job_type="实习", category="AI/大模型"), top_k=5)
    assert meta["filtered_count"] == 1
    assert [j.id for j, _ in hits] == ["j1"]

    # Tool integration: search_jobs emits job_matches output card & save_job adds to store
    ctx.job_store = store
    ctx.job_retriever = ret
    reg = default_registry()
    res = await reg.call("search_jobs", {"query": "RAG", "city": "杭州", "job_type": "实习"}, ctx)
    assert res.ok and res.content["jobs"][0]["job_id"] == "j1"
    assert any(o["type"] == "job_matches" for o in ctx.outputs)

    saved = await reg.call("save_job", {"raw_text": "【Go 兼职开发】公司：青蛙\n地点：远程 | 500元/天\nGo 后端"}, ctx)
    assert saved.ok and saved.content["saved"]["job_type"] == "兼职"
    assert store.get(saved.content["saved"]["job_id"]) is not None


def test_api_upload_resume_and_import_job(monkeypatch):
    base = main.get_settings()
    monkeypatch.setattr(main, "get_settings", lambda: base.model_copy(
        update={"database_url": "", "redis_url": "", "siliconflow_api_key": ""}))
    client = TestClient(main.create_app())

    # Upload markdown resume with PII masking enabled
    r = client.post(
        "/api/resumes/upload",
        files={"file": ("my_cv.md", "# 张三\n电话 13911112222 邮箱 zhang@test.com\n熟练 Python FastAPI".encode())},
        data={"mask_pii": "true"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["masked"] is True and "139****2222" in body["preview"] and "1111" not in body["preview"]

    # Import pasted JD and filter /api/jobs
    imp = client.post("/api/jobs/import", json={
        "raw_text": "【AI Agent 实习生】\n公司：极客科技\n地点：杭州 | 320元/天\n要求：熟悉 Python、RAG、FastAPI",
    })
    assert imp.status_code == 200
    jid = imp.json()["job"]["job_id"]

    listed = client.get("/api/jobs", params={"city": "杭州", "job_type": "实习", "category": "AI/大模型"}).json()
    assert any(j["job_id"] == jid for j in listed)
