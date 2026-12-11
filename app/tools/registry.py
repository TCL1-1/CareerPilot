"""Tool registry: register local Python functions or external MCP tools as LLM tools.

- Local Python functions: JSON Schema generated from type hints via Pydantic; arguments validated before call.
- External / MCP tools: registered dynamically from JSON Schema via ``register_external``, transparent to the Agent.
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
    args_model: type[BaseModel] | None
    ctx_param: str | None
    requires_confirmation: bool = False
    is_output: bool = False  # "output tools" carry structured results to the UI (ADR-0006)
    raw_schema: dict[str, Any] | None = None
    source: str = "builtin"

    def schema(self) -> dict[str, Any]:
        if self.raw_schema is not None:
            params = _strip_titles(self.raw_schema)
        else:
            assert self.args_model is not None
            params = _strip_titles(self.args_model.model_json_schema())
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


def _validate_raw_schema(schema: dict[str, Any], args: dict[str, Any]) -> str | None:
    """Lightweight JSON-Schema check for dynamically registered MCP tools."""
    required = schema.get("required") or []
    missing = [k for k in required if k not in args]
    if missing:
        return f"missing required arguments: {missing}"
    props = schema.get("properties") or {}
    if schema.get("additionalProperties") is False:
        extra = [k for k in args if k not in props]
        if extra:
            return f"unexpected arguments: {extra}"
    return None


@dataclass
class ToolRegistry:
    tools: dict[str, ToolSpec] = field(default_factory=dict)

    def copy(self) -> ToolRegistry:
        return ToolRegistry(tools=dict(self.tools))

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

    def register_external(
        self,
        name: str,
        description: str,
        parameters_schema: dict[str, Any],
        handler: Callable[[dict[str, Any]], Any],
        *,
        requires_confirmation: bool = False,
        is_output: bool = False,
        source: str = "mcp",
        overwrite: bool = False,
    ) -> ToolSpec:
        """Register an external tool (e.g. discovered from an MCP server) using its JSON Schema."""
        if name in self.tools and not overwrite:
            raise ValueError(f"tool {name!r} already registered")
        spec = ToolSpec(
            name=name,
            description=description,
            fn=handler,
            args_model=None,
            ctx_param=None,
            requires_confirmation=requires_confirmation,
            is_output=is_output,
            raw_schema=dict(parameters_schema),
            source=source,
        )
        self.tools[name] = spec
        return spec

    def schemas(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        return [t.schema() for n, t in self.tools.items() if names is None or n in names]

    def get(self, name: str) -> ToolSpec | None:
        return self.tools.get(name)

    def names_by_source(self, source: str) -> list[str]:
        return [n for n, t in self.tools.items() if t.source == source]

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

        if spec.raw_schema is not None:
            if not isinstance(args, dict):
                return done(False, error="arguments must be a JSON object")
            if err := _validate_raw_schema(spec.raw_schema, args):
                return done(False, error=f"invalid arguments: {err}")
            try:
                if inspect.iscoroutinefunction(spec.fn):
                    result = await asyncio.wait_for(spec.fn(args), timeout_s)
                else:
                    result = await asyncio.wait_for(asyncio.to_thread(spec.fn, args), timeout_s)
            except TimeoutError:
                return done(False, error=f"tool timed out after {timeout_s}s")
            except ToolError as e:
                return done(False, error=str(e))
            except Exception as e:  # noqa: BLE001
                return done(False, error=f"{type(e).__name__}: {e}")
            return done(True, result)

        assert spec.args_model is not None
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
