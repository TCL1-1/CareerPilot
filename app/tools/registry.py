"""Tool registry: register Python functions as LLM tools.

- JSON Schema is generated from type hints (via a Pydantic model built from the signature).
- Arguments from the LLM are validated before the call; validation errors go back to the model.
- Sync functions run in a worker thread; every call has a timeout.
- A parameter annotated with ``ToolContext`` is injected by the runtime and hidden from the schema.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, get_type_hints

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from app.tools.context import ToolContext


@dataclass
class ToolSpec:
    name: str
    description: str
    fn: Callable[..., Any]
    args_model: type[BaseModel]
    ctx_param: str | None
    requires_confirmation: bool = False
    is_output: bool = False  # "output tools" carry structured results to the UI (ADR-0006)

    def schema(self) -> dict[str, Any]:
        params = self.args_model.model_json_schema()
        params = _strip_titles(params)
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }


@dataclass
class ToolResult:
    name: str
    ok: bool
    content: Any
    duration_ms: float
    error: str | None = None

    def to_message_content(self, max_chars: int) -> str:
        body = self.content if self.ok else {"error": self.error}
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, default=str)
        if len(text) > max_chars:
            text = text[:max_chars] + f"\n...[truncated {len(text) - max_chars} chars]"
        return text


def _strip_titles(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_titles(v) for k, v in obj.items() if k != "title"}
    if isinstance(obj, list):
        return [_strip_titles(v) for v in obj]
    return obj


@dataclass
class ToolRegistry:
    tools: dict[str, ToolSpec] = field(default_factory=dict)

    def tool(
        self,
        name: str | None = None,
        *,
        requires_confirmation: bool = False,
        is_output: bool = False,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.register(fn, name=name, requires_confirmation=requires_confirmation, is_output=is_output)
            return fn

        return deco

    def register(
        self,
        fn: Callable[..., Any],
        *,
        name: str | None = None,
        requires_confirmation: bool = False,
        is_output: bool = False,
    ) -> ToolSpec:
        tool_name = name or fn.__name__
        if tool_name in self.tools:
            raise ValueError(f"tool {tool_name!r} already registered")
        doc = inspect.getdoc(fn) or ""
        description, arg_docs = _parse_doc(doc)
        hints = get_type_hints(fn)
        fields: dict[str, Any] = {}
        ctx_param = None
        for pname, param in inspect.signature(fn).parameters.items():
            ann = hints.get(pname, Any)
            if ann is ToolContext:
                ctx_param = pname
                continue
            default = ... if param.default is inspect.Parameter.empty else param.default
            fields[pname] = (ann, Field(default, description=arg_docs.get(pname)))
        model = create_model(f"{tool_name}_args", __config__=ConfigDict(extra="forbid"), **fields)
        spec = ToolSpec(tool_name, description, fn, model, ctx_param, requires_confirmation, is_output)
        self.tools[tool_name] = spec
        return spec

    def schemas(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        return [t.schema() for n, t in self.tools.items() if names is None or n in names]

    def get(self, name: str) -> ToolSpec | None:
        return self.tools.get(name)

    async def call(self, name: str, raw_args: str | dict[str, Any], ctx: ToolContext,
                   timeout_s: float = 15.0) -> ToolResult:
        start = time.perf_counter()

        def done(ok: bool, content: Any = None, error: str | None = None) -> ToolResult:
            return ToolResult(name, ok, content, (time.perf_counter() - start) * 1000, error)

        spec = self.tools.get(name)
        if spec is None:
            return done(False, error=f"unknown tool {name!r}; available: {sorted(self.tools)}")
        try:
            args = json.loads(raw_args or "{}") if isinstance(raw_args, str) else dict(raw_args)
        except json.JSONDecodeError as e:
            return done(False, error=f"arguments are not valid JSON: {e}")
        try:
            parsed = spec.args_model.model_validate(args)
        except ValidationError as e:
            return done(False, error=f"invalid arguments: {e.errors(include_url=False)}")

        kwargs = {k: getattr(parsed, k) for k in spec.args_model.model_fields}
        if spec.ctx_param:
            kwargs[spec.ctx_param] = ctx
        try:
            if inspect.iscoroutinefunction(spec.fn):
                result = await asyncio.wait_for(spec.fn(**kwargs), timeout_s)
            else:
                result = await asyncio.wait_for(asyncio.to_thread(spec.fn, **kwargs), timeout_s)
        except TimeoutError:
            return done(False, error=f"tool timed out after {timeout_s}s")
        except ToolError as e:
            return done(False, error=str(e))
        except Exception as e:  # noqa: BLE001 - surface any tool failure to the model, never crash the loop
            return done(False, error=f"{type(e).__name__}: {e}")
        if isinstance(result, BaseModel):
            result = result.model_dump(exclude_none=True)
        return done(True, result)


class ToolError(Exception):
    """Expected, user-facing tool failure (e.g. resource not found)."""


def _parse_doc(doc: str) -> tuple[str, dict[str, str]]:
    """Split a docstring into description and ``Args:`` section (Google style)."""
    desc_lines, arg_docs, in_args = [], {}, False
    for line in doc.splitlines():
        s = line.strip()
        if s.lower() in {"args:", "arguments:", "参数:", "参数："}:
            in_args = True
            continue
        if in_args and ":" in s:
            k, v = s.split(":", 1)
            arg_docs[k.strip()] = v.strip()
        elif not in_args:
            desc_lines.append(line)
    return "\n".join(desc_lines).strip(), arg_docs
