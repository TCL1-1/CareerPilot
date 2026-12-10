"""Per-session state and optional Stage-2 backends handed to tools at runtime."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.store import ApplicationStore, DocumentStore, ReminderStore

if TYPE_CHECKING:
    from app.rag.embeddings import Embedder
    from app.rag.job_search import InMemoryJobBackend, JobRetriever
    from app.rag.retriever import KnowledgeRetriever
    from app.store.pg import PGStore


@dataclass
class ToolContext:
    session_id: str
    docs: DocumentStore
    applications: ApplicationStore = field(default_factory=ApplicationStore)
    reminders: ReminderStore = field(default_factory=ReminderStore)
    resume_id: str | None = None
    user_facts: list[str] = field(default_factory=list)  # stand-in for long-term memory until stage 3
    outputs: list[dict[str, Any]] = field(default_factory=list)  # structured results from output tools
    kb_retriever: KnowledgeRetriever | None = None
    job_retriever: JobRetriever | None = None
    job_store: InMemoryJobBackend | None = None
    pg: PGStore | None = None
    embedder: Embedder | None = None
