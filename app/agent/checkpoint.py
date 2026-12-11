"""HITL Checkpoint persistence (in-memory and Redis) for suspending and resuming agent runs."""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

CheckpointStatus = Literal["pending", "approved", "rejected"]


@dataclass
class Checkpoint:
    checkpoint_id: str
    session_id: str
    user_id: str = "default"
    resume_id: str | None = None
    user_message: str = ""
    step: int = 1
    pending_calls: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    context_summary: str = ""
    context_summary_upto_turn: int = 0
    status: CheckpointStatus = "pending"
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    @classmethod
    def create(
        cls,
        *,
        session_id: str,
        step: int,
        pending_calls: list[dict[str, Any]],
        history: list[dict[str, Any]],
        user_id: str = "default",
        resume_id: str | None = None,
        user_message: str = "",
        context_summary: str = "",
        context_summary_upto_turn: int = 0,
    ) -> Checkpoint:
        return cls(
            checkpoint_id=f"cp_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            user_id=user_id,
            resume_id=resume_id,
            user_message=user_message,
            step=step,
            pending_calls=list(pending_calls),
            history=list(history),
            context_summary=context_summary,
            context_summary_upto_turn=context_summary_upto_turn,
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> Checkpoint:
        d = json.loads(raw)
        return cls(**d)


class CheckpointStore(Protocol):
    def save(self, checkpoint: Checkpoint) -> None: ...
    def get(self, checkpoint_id: str) -> Checkpoint | None: ...
    def delete(self, checkpoint_id: str) -> None: ...


class InMemoryCheckpointStore:
    def __init__(self) -> None:
        self._items: dict[str, Checkpoint] = {}

    def save(self, checkpoint: Checkpoint) -> None:
        self._items[checkpoint.checkpoint_id] = checkpoint

    def get(self, checkpoint_id: str) -> Checkpoint | None:
        return self._items.get(checkpoint_id)

    def delete(self, checkpoint_id: str) -> None:
        self._items.pop(checkpoint_id, None)


class RedisCheckpointStore:
    """Persists suspended HITL checkpoints in Redis with TTL."""

    def __init__(self, redis_url: str, ttl_s: int = 3600, prefix: str = "careerpilot:checkpoint:"):
        import redis

        self.client = redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=3)
        self.client.ping()
        self.ttl_s = ttl_s
        self.prefix = prefix

    def _key(self, checkpoint_id: str) -> str:
        return f"{self.prefix}{checkpoint_id}"

    def save(self, checkpoint: Checkpoint) -> None:
        self.client.setex(self._key(checkpoint.checkpoint_id), self.ttl_s, checkpoint.to_json())

    def get(self, checkpoint_id: str) -> Checkpoint | None:
        raw = self.client.get(self._key(checkpoint_id))
        return Checkpoint.from_json(raw) if raw else None

    def delete(self, checkpoint_id: str) -> None:
        self.client.delete(self._key(checkpoint_id))
