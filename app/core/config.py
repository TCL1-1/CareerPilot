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

    # Stage 1: demo data is read from the eval fixtures (see docs/adr/0007).
    data_dir: Path = ROOT / "evals" / "fixtures"
    prompt_version: str = "v1"


@lru_cache
def get_settings() -> Settings:
    return Settings()
