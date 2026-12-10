from app.tools.context import ToolContext
from app.tools.registry import ToolError, ToolRegistry, ToolResult, ToolSpec

__all__ = ["ToolContext", "ToolError", "ToolRegistry", "ToolResult", "ToolSpec", "default_registry"]


def default_registry() -> ToolRegistry:
    from app.tools.builtin import registry

    return registry
