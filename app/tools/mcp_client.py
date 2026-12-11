"""Standard MCP (Model Context Protocol) JSON-RPC 2.0 stdio client and ToolRegistry adapter.

Connects to any MCP-compliant stdio server:
    initialize -> notifications/initialized -> tools/list -> tools/call
Discovered tools are registered into ``ToolRegistry`` transparently via ``mount_mcp_server``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.tools.registry import ToolError, ToolRegistry

log = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2024-11-05"


@dataclass
class MCPToolDef:
    name: str
    description: str
    input_schema: dict[str, Any]


class MCPStdioClient:
    """Async MCP client over subprocess stdio (newline-delimited JSON-RPC 2.0)."""

    def __init__(
        self,
        command: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout_s: float = 15.0,
    ):
        self.command = list(command)
        self.cwd = cwd
        self.env = env
        self.timeout_s = timeout_s
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._next_id = 0
        self.server_info: dict[str, Any] = {}
        self.protocol_version: str = ""

    @property
    def connected(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def __aenter__(self) -> MCPStdioClient:
        await self.connect()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def connect(self) -> dict[str, Any]:
        if self.connected:
            return self.server_info
        child_env = os.environ.copy()
        child_env["PYTHONUTF8"] = "1"
        if self.env:
            child_env.update(self.env)

        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.cwd) if self.cwd else None,
            env=child_env,
        )
        res = await self._rpc("initialize", {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "careerpilot", "version": "0.5.0"},
        })
        self.server_info = res.get("serverInfo") or {}
        self.protocol_version = res.get("protocolVersion") or ""
        await self._notify("notifications/initialized")
        log.info("Connected to MCP server %s (protocol %s)", self.server_info, self.protocol_version)
        return self.server_info

    async def list_tools(self) -> list[MCPToolDef]:
        res = await self._rpc("tools/list", {})
        return [
            MCPToolDef(
                name=t["name"],
                description=t.get("description") or "",
                input_schema=t.get("inputSchema") or {"type": "object", "properties": {}},
            )
            for t in (res.get("tools") or [])
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        res = await self._rpc("tools/call", {"name": name, "arguments": arguments})
        is_error = bool(res.get("isError"))
        parts = res.get("content") or []
        texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"]
        joined = "\n".join(texts).strip()
        if is_error:
            raise ToolError(joined or f"MCP tool {name} returned an error")
        if joined:
            try:
                return json.loads(joined)
            except json.JSONDecodeError:
                return joined
        return res

    async def close(self) -> None:
        if self._proc is None:
            return
        proc, self._proc = self._proc, None
        try:
            if proc.stdin and not proc.stdin.is_closing():
                proc.stdin.close()
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except TimeoutError:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception as e:  # noqa: BLE001
            log.debug("MCP client close warning: %s", e)

    async def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self.connected or self._proc is None or self._proc.stdin is None:
            raise RuntimeError("MCP client is not connected")
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._lock:
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

    async def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.connected or self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("MCP client is not connected")
        async with self._lock:
            self._next_id += 1
            req_id = self._next_id
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            self._proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            await self._proc.stdin.drain()

            raw = await asyncio.wait_for(self._proc.stdout.readline(), timeout=self.timeout_s)
            if not raw:
                stderr_txt = ""
                if self._proc.stderr:
                    stderr_txt = (await self._proc.stderr.read()).decode("utf-8", errors="replace")
                raise RuntimeError(f"MCP server closed stream unexpectedly: {stderr_txt.strip()}")
            resp = json.loads(raw.decode("utf-8"))
            if "error" in resp and resp["error"]:
                err = resp["error"]
                raise RuntimeError(f"MCP RPC error {err.get('code')}: {err.get('message')}")
            return resp.get("result") or {}


async def mount_mcp_server(
    registry: ToolRegistry,
    client: MCPStdioClient,
    *,
    prefix: str = "",
    source: str = "mcp",
) -> list[str]:
    """Discover tools from a connected MCP client and register them into ``registry``."""
    if not client.connected:
        await client.connect()
    tools = await client.list_tools()
    registered: list[str] = []
    for t in tools:
        reg_name = f"{prefix}{t.name}"

        async def _invoke(args: dict[str, Any], _tname: str = t.name) -> Any:
            return await client.call_tool(_tname, args)

        registry.register_external(
            name=reg_name,
            description=t.description,
            parameters_schema=t.input_schema,
            handler=_invoke,
            source=source,
            overwrite=True,
        )
        registered.append(reg_name)
    return registered


def default_career_mcp_command(root_dir: Path) -> list[str]:
    return [sys.executable, str(root_dir / "scripts" / "mcp_career_server.py")]
