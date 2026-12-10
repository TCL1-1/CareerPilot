"""Short-term session persistence: in-memory and Redis implementations."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.context import ContextState

log = logging.getLogger(__name__)


@dataclass
class SessionData:
    session_id: str
    user_id: str = "default"
    resume_id: str | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    context_state: ContextState = field(default_factory=ContextState)

    def to_json(self) -> str:
        return json.dumps({
            "session_id": self.session_id,
            "user_id": self.user_id,
            "resume_id": self.resume_id,
            "history": self.history,
            "context_state": {
                "summary": self.context_state.summary,
                "summary_upto_turn": self.context_state.summary_upto_turn,
            },
        }, ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> SessionData:
        d = json.loads(raw)
        cs = d.get("context_state") or {}
        return cls(
            session_id=d["session_id"],
            user_id=d.get("user_id", "default"),
            resume_id=d.get("resume_id"),
            history=list(d.get("history") or []),
            context_state=ContextState(
                summary=cs.get("summary", ""),
                summary_upto_turn=int(cs.get("summary_upto_turn", 0)),
            ),
        )


class SessionStore(Protocol):
    def get(self, session_id: str) -> SessionData | None: ...
    def save(self, data: SessionData) -> None: ...
    def delete(self, session_id: str) -> None: ...


class InMemorySessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, SessionData] = {}

    def get(self, session_id: str) -> SessionData | None:
        return self._sessions.get(session_id)

    def save(self, data: SessionData) -> None:
        self._sessions[data.session_id] = data

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)


class RedisSessionStore:
    """Persists chat sessions and compressed summary state in Redis with TTL."""

    def __init__(self, redis_url: str, ttl_s: int = 86400 * 7, prefix: str = "careerpilot:session:"):
        import redis

        self.client = redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=3)
        self.client.ping()
        self.ttl_s = ttl_s
        self.prefix = prefix

    def _key(self, session_id: str) -> str:
        return f"{self.prefix}{session_id}"

    def get(self, session_id: str) -> SessionData | None:
        raw = self.client.get(self._key(session_id))
        return SessionData.from_json(raw) if raw else None

    def save(self, data: SessionData) -> None:
        self.client.setex(self._key(data.session_id), self.ttl_s, data.to_json())

    def delete(self, session_id: str) -> None:
        self.client.delete(self._key(session_id))
