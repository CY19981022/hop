"""Minimal MCP server over stdio (newline-delimited JSON-RPC 2.0). OWNER: module G.

Implemented: ``initialize`` / ``notifications/initialized`` / ``ping`` / ``tools/list`` /
``tools/call``.  Everything else answers ``-32601``.  Zero dependencies on purpose (the project
rule is stdlib-only at runtime; the protocol surface needed for tools is tiny).

Rules this module enforces:
* stdout carries protocol messages only - nothing else may print there (logs go to stderr);
* a request never crashes the loop: tool exceptions become ``isError`` results, protocol
  problems become JSON-RPC errors, notifications are never answered.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from typing import Any, TextIO

import hop
from hop.mcp.tools import TOOLS, ToolError, call_tool

# newest first; the first entry is what we answer with when the client asks for something unknown
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

INSTRUCTIONS = (
    "Hop hands a coding session to another agent. Typical flow: hop_status (limit hit?) -> "
    "hop_pack (write .hop/pack-*.md, secrets redacted) -> hop_read_pack. Agent names: claude, "
    "codex, gemini, opencode."
)


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class McpServer:
    """Transport-independent request handler: ``handle(message) -> response | None``."""

    def __init__(self) -> None:
        self.initialized = False
        self.protocol_version = PROTOCOL_VERSIONS[0]

    # -- public ---------------------------------------------------------------------------
    def handle(self, message: Any) -> Any:
        """Handle one decoded JSON value (object or batch). Returns the reply or ``None``."""
        if isinstance(message, list):
            if not message:
                return _error(None, INVALID_REQUEST, "empty batch")
            replies = [r for r in (self._handle_one(m) for m in message) if r is not None]
            return replies or None
        return self._handle_one(message)

    def handle_line(self, line: str) -> str | None:
        """Decode one line of input and return the encoded reply line (or ``None``)."""
        line = line.strip()
        if not line:
            return None
        try:
            message = json.loads(line)
        except ValueError:
            return json.dumps(_error(None, PARSE_ERROR, "parse error"))
        reply = self.handle(message)
        return None if reply is None else json.dumps(reply, ensure_ascii=False)

    # -- dispatch -------------------------------------------------------------------------
    def _handle_one(self, msg: Any) -> dict[str, Any] | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, INVALID_REQUEST, "not a JSON-RPC 2.0 message")
        method = msg.get("method")
        has_id = "id" in msg
        req_id = msg.get("id")
        if method is None:  # a response to something we never sent; ignore
            return None if not has_id else _error(req_id, INVALID_REQUEST, "missing method")
        if not isinstance(method, str):
            return _error(req_id if has_id else None, INVALID_REQUEST, "method must be a string")
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(req_id, INVALID_PARAMS, "params must be an object") if has_id else None
        handler = {
            "initialize": self._initialize,
            "ping": lambda p: {},
            "tools/list": self._tools_list,
            "tools/call": self._tools_call,
        }.get(method)
        if not has_id:  # notification: never answer (notifications/initialized, cancelled, ...)
            if method == "notifications/initialized":
                self.initialized = True
            return None
        if handler is None:
            return _error(req_id, METHOD_NOT_FOUND, f"method not found: {method}")
        try:
            return {"jsonrpc": "2.0", "id": req_id, "result": handler(params)}
        except ToolError as e:  # bad tools/call params
            return _error(req_id, INVALID_PARAMS, str(e))
        except Exception as e:  # pragma: no cover - defensive; never kill the loop
            print(f"hop mcp: internal error in {method}: {e!r}", file=sys.stderr)
            return _error(req_id, INTERNAL_ERROR, "internal error")

    # -- methods --------------------------------------------------------------------------
    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        wanted = params.get("protocolVersion")
        self.protocol_version = wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {
            "protocolVersion": self.protocol_version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "hop", "title": "Hop handoff", "version": hop.__version__},
            "instructions": INSTRUCTIONS,
        }

    def _tools_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"tools": [t.descriptor() for t in TOOLS.values()]}

    def _tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOLS:
            raise ToolError(f"unknown tool: {name!r}")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolError("arguments must be an object")
        return call_tool(name, arguments).to_mcp()


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Blocking read-eval loop until EOF on ``stdin``. Returns the process exit code."""
    if stdin is None:
        stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    restore: tuple[int, int, Any] | None = None
    if stdout is None:
        # Keep the real fd 1 for protocol messages only: anything else that writes to stdout (a
        # stray print, a child process that inherits fd 1) is redirected to stderr meanwhile.
        saved_fd = os.dup(1)
        proto_fd = os.dup(1)
        os.dup2(2, 1)
        restore = (saved_fd, 1, sys.stdout)
        sys.stdout = sys.stderr
        stdout = os.fdopen(proto_fd, "w", encoding="utf-8", newline="\n", buffering=1)
    server = McpServer()
    try:
        for line in stdin:
            reply = server.handle_line(line)
            if reply is not None:
                stdout.write(reply + "\n")
                stdout.flush()
        return 0
    except (OSError, ValueError) as e:  # stdin not readable / closed pipe on stdout
        print(f"hop mcp: stdio error: {e}", file=sys.stderr)
        return 1
    finally:
        if restore is not None:
            saved_fd, target, old_stdout = restore
            with contextlib.suppress(OSError):
                stdout.close()
            os.dup2(saved_fd, target)
            os.close(saved_fd)
            sys.stdout = old_stdout
