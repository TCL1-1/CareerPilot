"""Application settings, loaded from environment variables and an optional .env file."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"

    llm_model: str = "deepseek-flash"
    llm_fallback_model: str | None = "deepseek-v4-pro"
    judge_model: str = "deepseek-v4-pro"
    llm_timeout_s: float = 60.0
    llm_max_retries: int = 2
    llm_temperature: float = 0.3

    agent_max_steps: int = 8
    tool_timeout_s: float = 15.0
    tool_result_max_chars: int = 4000

    # Stage 2: SiliconFlow Embedding + Rerank
    siliconflow_api_key: str = ""
    siliconflow_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_model: str = "BAAI/bge-m3"
    embedding_dim: int = 1024
    rerank_model: str = "BAAI/bge-reranker-v2-m3"

    # Stage 2: Storage & RAG
    database_url: str = ""
    redis_url: str = "redis://localhost:6379/0"
    rag_mode: str = "hybrid_rerank"  # bm25 | vector | hybrid | hybrid_rerank
    rag_chunk_strategy: str = "markdown"  # markdown | fixed
    rag_query_rewrite: bool = False

    # Stage 3: Context & Memory management
    context_max_tokens: int = 6000
    context_recent_turns: int = 4
    context_fold_old_tools: bool = True
    context_enable_summary: bool = True
    memory_recall_top_k: int = 6
    session_ttl_s: int = 86400 * 7

    # Stage 4: Observability (Langfuse Cloud optional dual-sink)
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # Stage 5: Advanced Agent (HITL, Reflection, Orchestration Mode, MCP)
    agent_mode: str = "react"  # react | auto | plan | supervisor | langgraph
    agent_enable_hitl: bool = True
    agent_enable_reflection: bool = False
    checkpoint_ttl_s: int = 3600
    mcp_enabled: bool = True

    # Stage 6: Guardrails, Quota & Semantic Cache
    guardrails_enabled: bool = True
    guardrails_mask_output_pii: bool = True
    rate_limit_rpm: int = 20
    daily_token_budget: int = 200_000
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: float = 0.82
    semantic_cache_ttl_s: int = 86400

    # Fixture/seed directories
    data_dir: Path = ROOT / "evals" / "fixtures"
    kb_dir: Path = ROOT / "data" / "kb"
    seed_jobs_path: Path = ROOT / "data" / "seed_jobs.json"
    prompt_version: str = "v4"


@lru_cache
def get_settings() -> Settings:
    return Settings()
