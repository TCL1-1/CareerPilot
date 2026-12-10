"""Incrementally index KB documents (markdown + fixed chunks), jobs, and seed resumes into PostgreSQL + pgvector.

Usage:
    uv run python scripts/index_data.py [--force]
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.rag.embeddings import SiliconFlowClient
from app.rag.indexer import sync_jobs_to_pg, sync_kb_to_pg, sync_resumes_to_pg
from app.store.pg import PGStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


async def main_async(force: bool) -> int:
    s = get_settings()
    if not s.database_url:
        print("DATABASE_URL is not set (configure it in .env)", file=sys.stderr)
        return 2
    if not s.siliconflow_api_key:
        print("SILICONFLOW_API_KEY is not set (configure it in .env)", file=sys.stderr)
        return 2

    pg = PGStore(s.database_url)
    embedder = SiliconFlowClient(s)
    try:
        resumes_n = sync_resumes_to_pg(pg, s.data_dir / "resumes")
        print(f"Resumes synced: {resumes_n}")

        kb_stats = await sync_kb_to_pg(pg, embedder, [s.data_dir / "kb", s.kb_dir], force=force)
        print(f"KB synced: total={kb_stats.total} indexed={kb_stats.indexed} "
              f"skipped={kb_stats.skipped} deleted={kb_stats.deleted} chunks={kb_stats.chunks}")

        job_stats = await sync_jobs_to_pg(pg, embedder, s.data_dir / "jobs", s.seed_jobs_path, force=force)
        print(f"Jobs synced: total={job_stats.total} indexed={job_stats.indexed} skipped={job_stats.skipped}")
    finally:
        pg.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="re-index all docs ignoring content_hash")
    return asyncio.run(main_async(ap.parse_args().force))


if __name__ == "__main__":
    sys.exit(main())
