from app.tools.context import ToolContext
from app.tools.mcp_client import MCPStdioClient, MCPToolDef, default_career_mcp_command, mount_mcp_server
from app.tools.registry import ToolError, ToolRegistry, ToolResult, ToolSpec

__all__ = [
    "MCPStdioClient",
    "MCPToolDef",
    "ToolContext",
    "ToolError",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "default_career_mcp_command",
    "default_registry",
    "mount_mcp_server",
]


def default_registry() -> ToolRegistry:
    from app.tools.builtin import registry

    return registry.copy()
