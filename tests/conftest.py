from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.core.config import get_settings
from app.llm import ChatResult, Delta, ToolCall, Usage
from app.store import DocumentStore
from app.tools import ToolContext


class FakeLLM:
    """Replays scripted responses; records the messages it was called with."""

    def __init__(self, script: list[ChatResult]):
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def stream(self, messages, tools=None, **kw) -> AsyncIterator[Delta | ChatResult]:
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools, **kw})
        res = self.script.pop(0)
        if res.content and not res.tool_calls:
            for ch in res.content:
                yield Delta(ch)
        res.usage = Usage(prompt_tokens=10, completion_tokens=5, calls=1)
        yield res

    async def chat(self, messages, tools=None, **kw) -> ChatResult:
        out = None
        async for x in self.stream(messages, tools, **kw):
            out = x
        return out


def call(name: str, args: str, id: str = "c1") -> ToolCall:
    return ToolCall(id, name, args)


@pytest.fixture
def docs() -> DocumentStore:
    return DocumentStore(get_settings().data_dir)


@pytest.fixture
def ctx(docs) -> ToolContext:
    return ToolContext(session_id="t", docs=docs, resume_id="r001")
