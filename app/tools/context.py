"""Per-session state handed to tools at runtime."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.store import ApplicationStore, DocumentStore, ReminderStore


@dataclass
class ToolContext:
    session_id: str
    docs: DocumentStore
    applications: ApplicationStore = field(default_factory=ApplicationStore)
    reminders: ReminderStore = field(default_factory=ReminderStore)
    resume_id: str | None = None
    user_facts: list[str] = field(default_factory=list)  # stand-in for long-term memory until stage 3
    outputs: list[dict[str, Any]] = field(default_factory=list)  # structured results from output tools
