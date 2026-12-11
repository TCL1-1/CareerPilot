"""Events emitted by the agent loop; streamed to the UI over SSE and consumed by the eval runner."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

EventType = Literal[
    "step",
    "token",
    "tool_call",
    "tool_result",
    "output",
    "approval_required",
    "approval",
    "plan",
    "plan_step",
    "reflection",
    "handoff",
    "final",
    "error",
]


@dataclass
class Event:
    type: EventType
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
