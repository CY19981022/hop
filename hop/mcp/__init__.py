"""Hop MCP server and agent-integration installer. OWNER: module G.

* ``hop.mcp.protocol`` - zero-dependency stdio JSON-RPC 2.0 / MCP server loop.
* ``hop.mcp.tools``    - the four Hop tools (``hop_pack``, ``hop_list_sessions``,
  ``hop_read_pack``, ``hop_status``); they call only public functions of other modules.
* ``hop.mcp.install``  - copies the skill / slash-command files in ``hop/mcp/data`` (a mirror of
  the repo's ``skills/`` directory) into an agent's user config directory.
"""

from hop.mcp.protocol import PROTOCOL_VERSIONS, McpServer, serve_stdio
from hop.mcp.tools import TOOLS, Tool, ToolResult, call_tool

__all__ = [
    "PROTOCOL_VERSIONS",
    "TOOLS",
    "McpServer",
    "Tool",
    "ToolResult",
    "call_tool",
    "serve_stdio",
]
