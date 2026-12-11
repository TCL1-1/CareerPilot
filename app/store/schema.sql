-- CareerPilot PostgreSQL + pgvector schema (Stage 2)
-- Embedding dimension: 1024 (BAAI/bge-m3 via SiliconFlow)

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS resumes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    filename TEXT,
    content TEXT NOT NULL,
    masked_content TEXT,
    embedding vector(1024),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    job_type TEXT NOT NULL DEFAULT '全职',     -- 全职 | 实习 | 兼职
    category TEXT NOT NULL DEFAULT '其他',     -- AI/大模型 | 后端 | 前端 | 算法 | 数据 | 测试 | 运维/Infra | 其他
    salary_min_k REAL,
    salary_max_k REAL,
    salary_months REAL,
    daily_wage REAL,
    education TEXT,
    min_years REAL,
    max_years REAL,
    content TEXT NOT NULL,
    content_hash TEXT,
    source TEXT NOT NULL DEFAULT 'seed',       -- fixture | seed | user_import
    embedding vector(1024),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_jobs_filters ON jobs (job_type, city, category);
CREATE INDEX IF NOT EXISTS idx_jobs_embedding_hnsw ON jobs USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS kb_docs (
    doc_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    tags TEXT[] NOT NULL DEFAULT '{}',
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS kb_chunks (
    id BIGSERIAL PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES kb_docs(doc_id) ON DELETE CASCADE,
    chunk_index INT NOT NULL,
    strategy TEXT NOT NULL DEFAULT 'markdown', -- markdown | fixed
    heading TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    token_count INT NOT NULL DEFAULT 0,
    embedding vector(1024),
    UNIQUE (doc_id, strategy, chunk_index)
);

CREATE INDEX IF NOT EXISTS idx_kb_chunks_strategy ON kb_chunks (strategy);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_embedding_hnsw ON kb_chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS applications (
    id BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL,
    company TEXT NOT NULL,
    position TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'to_apply',
    job_id TEXT,
    note TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_applications_session ON applications (session_id, status);

CREATE TABLE IF NOT EXISTS reminders (
    id BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL,
    title TEXT NOT NULL,
    due TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Stage 3: Long-term memory (semantic / episodic / preference) with conflict superseding
CREATE TABLE IF NOT EXISTS memories (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',
    mem_type TEXT NOT NULL DEFAULT 'preference', -- preference | profile | episodic
    key_topic TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    importance REAL NOT NULL DEFAULT 0.7,
    status TEXT NOT NULL DEFAULT 'active',       -- active | superseded | archived
    embedding vector(1024),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_accessed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_memories_user_status ON memories (user_id, status);
CREATE INDEX IF NOT EXISTS idx_memories_embedding_hnsw ON memories USING hnsw (embedding vector_cosine_ops);

-- Stage 4: Observability traces (dual-sink local store alongside optional Langfuse Cloud)
CREATE TABLE IF NOT EXISTS traces (
    trace_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL DEFAULT 'default',
    model TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL DEFAULT '',
    user_message TEXT NOT NULL DEFAULT '',
    final_preview TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',           -- ok | error
    error TEXT,
    steps INT NOT NULL DEFAULT 0,
    prompt_tokens INT NOT NULL DEFAULT 0,
    completion_tokens INT NOT NULL DEFAULT 0,
    reasoning_tokens INT NOT NULL DEFAULT 0,
    cache_hit_tokens INT NOT NULL DEFAULT 0,
    saved_tokens INT NOT NULL DEFAULT 0,
    cost_cny REAL NOT NULL DEFAULT 0.0,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    first_token_ms REAL,
    spans JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_traces_created_at ON traces (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_session ON traces (session_id);
