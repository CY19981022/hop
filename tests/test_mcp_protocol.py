"""MCP protocol tests: in-process McpServer + a real `python -m hop mcp` stdio subprocess.

Module G. No network, no accounts, no real agent sessions (HOME is a temp dir).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from hop.mcp.protocol import PROTOCOL_VERSIONS, McpServer
from hop.mcp.tools import TOOLS

EXPECTED_TOOLS = {"hop_pack", "hop_list_sessions", "hop_read_pack", "hop_status"}


def req(id_, method, params=None):
    msg = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


# --------------------------------------------------------------------------- in-process


def test_initialize_negotiates_version_and_declares_tools():
    s = McpServer()
    r = s.handle(req(1, "initialize", {"protocolVersion": "2024-11-05"}))
    assert r["id"] == 1
    assert r["result"]["protocolVersion"] == "2024-11-05"
    assert "tools" in r["result"]["capabilities"]
    assert r["result"]["serverInfo"]["name"] == "hop"
    # unknown future version -> we answer with our newest supported one
    r = McpServer().handle(req(2, "initialize", {"protocolVersion": "2099-01-01"}))
    assert r["result"]["protocolVersion"] == PROTOCOL_VERSIONS[0]


def test_initialized_notification_gets_no_reply():
    s = McpServer()
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert s.initialized
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/whatever"}) is None
    assert s.handle({"jsonrpc": "2.0", "method": "tools/list"}) is None  # notification form


def test_ping_and_unknown_method():
    s = McpServer()
    assert s.handle(req(5, "ping"))["result"] == {}
    r = s.handle(req(6, "resources/list"))
    assert r["error"]["code"] == -32601 and r["id"] == 6


def test_tools_list_has_four_well_formed_tools():
    r = McpServer().handle(req(1, "tools/list"))
    tools = {t["name"]: t for t in r["result"]["tools"]}
    assert set(tools) == EXPECTED_TOOLS == set(TOOLS)
    for t in tools.values():
        assert t["description"] and t["inputSchema"]["type"] == "object"
        assert t["inputSchema"]["additionalProperties"] is False
        assert isinstance(t["annotations"]["readOnlyHint"], bool)
    assert tools["hop_status"]["inputSchema"]["required"] == ["agent"]
    assert tools["hop_pack"]["annotations"]["readOnlyHint"] is False
    json.dumps(r)  # serialisable


def test_tools_call_errors():
    s = McpServer()
    assert s.handle(req(1, "tools/call", {"name": "nope"}))["error"]["code"] == -32602
    assert s.handle(req(2, "tools/call", {}))["error"]["code"] == -32602
    assert s.handle(req(3, "tools/call", {"name": "hop_status", "arguments": []}))["error"]
    # bad tool arguments are a *tool* error (isError), not a protocol error
    r = s.handle(req(4, "tools/call", {"name": "hop_status", "arguments": {}}))
    assert r["result"]["isError"] is True
    assert "agent" in r["result"]["content"][0]["text"]
    r = s.handle(req(5, "tools/call", {"name": "hop_status", "arguments": {"agent": "vim"}}))
    assert r["result"]["isError"] is True


def test_invalid_messages():
    s = McpServer()
    assert s.handle("hello")["error"]["code"] == -32600
    assert s.handle({"id": 1, "method": "ping"})["error"]["code"] == -32600  # no jsonrpc
    assert s.handle([])["error"]["code"] == -32600
    r = s.handle(req(1, "tools/list", params=[1]))
    assert r["error"]["code"] == -32602


def test_batch_and_line_handling():
    s = McpServer()
    out = s.handle([req(1, "ping"), {"jsonrpc": "2.0", "method": "notifications/initialized"}])
    assert [m["id"] for m in out] == [1]
    assert s.handle([{"jsonrpc": "2.0", "method": "notifications/initialized"}]) is None
    assert s.handle_line("   \n") is None
    assert json.loads(s.handle_line("{not json"))["error"]["code"] == -32700
    line = s.handle_line(json.dumps(req(9, "ping")))
    assert "\n" not in line and json.loads(line)["id"] == 9


# --------------------------------------------------------------------------- real stdio subprocess


class StdioClient:
    """Tiny MCP client driving `python -m hop mcp` through pipes."""

    def __init__(self, env: dict[str, str], cwd: Path) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hop", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=cwd,
        )
        self._id = 0

    def send_raw(self, line: str) -> None:
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def notify(self, method: str, params=None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(json.dumps(msg))

    def read(self, timeout: float = 20.0) -> dict:
        box: list[str] = []
        t = threading.Thread(target=lambda: box.append(self.proc.stdout.readline()), daemon=True)
        t.start()
        t.join(timeout)
        assert box, "server did not answer in time"
        assert box[0], "server closed stdout"
        return json.loads(box[0])

    def call(self, method: str, params=None) -> dict:
        self._id += 1
        self.send_raw(json.dumps(req(self._id, method, params)))
        reply = self.read()
        assert reply["id"] == self._id
        return reply

    def tool(self, name: str, **arguments) -> dict:
        return self.call("tools/call", {"name": name, "arguments": arguments})["result"]

    def close(self) -> tuple[int, str]:
        self.proc.stdin.close()
        rc = self.proc.wait(timeout=20)
        err = self.proc.stderr.read()
        self.proc.stdout.close()
        self.proc.stderr.close()
        return rc, err


# Worktree root, derived from this file (tests/<file>.py -> repo root), never hard-coded.
REPO_ROOT = Path(__file__).resolve().parents[1]


def child_env(base: dict[str, str]) -> dict[str, str]:
    """Env for `python -m hop` children: the *current worktree* wins over any editable install."""
    env = dict(base)
    old = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(REPO_ROOT) + (os.pathsep + old if old else "")
    env["PYTHONSAFEPATH"] = "1"  # do not prepend the child's cwd (the fixture repo) to sys.path
    return env


@pytest.fixture
def client(tmp_path, repo):
    home = tmp_path / "fake-home"
    home.mkdir()
    env = child_env(
        {
            **os.environ,
            "HOME": str(home),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "CODEX_HOME": str(home / ".codex"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_CONFIG_HOME": str(home / ".config"),
        }
    )
    c = StdioClient(env, repo)
    yield c
    if c.proc.poll() is None:
        c.proc.kill()
        c.proc.wait()


def test_stdio_end_to_end(client, repo):
    init = client.call(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        },
    )
    assert init["result"]["serverInfo"]["name"] == "hop"
    client.notify("notifications/initialized")

    listed = client.call("tools/list")["result"]["tools"]
    assert {t["name"] for t in listed} == EXPECTED_TOOLS

    # hop_pack: repo-only pack of the fixture repo
    res = client.tool("hop_pack", cwd=str(repo), target="codex")
    assert not res.get("isError"), res
    md = Path(res["structuredContent"]["markdown_path"])
    assert md.parent == repo / ".hop" and md.is_file()
    assert Path(res["structuredContent"]["json_path"]).is_file()
    assert "a.py" in md.read_text(encoding="utf-8")

    # hop_read_pack returns that very file
    res = client.tool("hop_read_pack", cwd=str(repo))
    assert res["structuredContent"]["path"] == str(md)
    assert "## Goal" in res["content"][0]["text"]

    # hop_list_sessions / hop_status on a store that does not exist: no crash
    res = client.tool("hop_list_sessions", cwd=str(repo))
    assert {g["agent"] for g in res["structuredContent"]["agents"]} >= {"claude", "opencode"}
    res = client.tool("hop_status", agent="codex", cwd=str(repo))
    assert not res.get("isError")
    assert res["structuredContent"]["state"] in {"unknown", "ok"}
    res = client.tool(
        "hop_status",
        agent="codex",
        cwd=str(repo),
        recent_text="You’ve hit your usage limit. Try again at 5:20 PM.",
    )
    assert res["structuredContent"]["state"] == "limit_reached"

    # robustness: garbage line -> parse error, server keeps serving
    client.send_raw("{broken")
    assert client.read()["error"]["code"] == -32700
    assert client.call("ping")["result"] == {}
    assert client.call("no/such")["error"]["code"] == -32601

    rc, err = client.close()
    assert rc == 0
    assert "Traceback" not in err


def test_stdio_stdout_is_protocol_only(client, repo):
    """Every stdout line must be a JSON-RPC message, even after tool calls that run git."""
    client.send_raw(
        json.dumps(req(1, "tools/call", {"name": "hop_pack", "arguments": {"cwd": str(repo)}}))
    )
    client.send_raw(json.dumps(req(2, "tools/list")))
    lines = [client.proc.stdout.readline(), client.proc.stdout.readline()]
    for ln in lines:
        msg = json.loads(ln)
        assert msg["jsonrpc"] == "2.0" and ("result" in msg or "error" in msg)
    assert client.close()[0] == 0


def test_cli_tools_and_config_subcommands(capsys):
    from hop.cli import main

    assert main(["mcp", "tools"]) == 0
    out = capsys.readouterr().out
    assert all(name in out for name in EXPECTED_TOOLS)
    assert main(["mcp", "config", "--agent", "claude"]) == 0
    assert "claude mcp add" in capsys.readouterr().out


def test_hop_mcp_serves_until_eof(monkeypatch, capsys):
    """`hop mcp` with no subcommand runs the serve loop."""
    from hop.commands import mcp as mcp_cmd

    seen = {}

    def fake_serve() -> int:
        seen["called"] = True
        return 0

    monkeypatch.setattr(mcp_cmd, "serve_stdio", fake_serve)
    from hop.cli import main

    assert main(["mcp"]) == 0 and seen["called"]


def test_serve_stdio_with_in_memory_streams():
    import io

    from hop.mcp.protocol import serve_stdio

    stdin = io.StringIO(
        json.dumps(req(1, "ping")) + "\n\n" + json.dumps(req(2, "tools/list")) + "\n"
    )
    stdout = io.StringIO()
    assert serve_stdio(stdin, stdout) == 0
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2]


def test_serve_stdio_unreadable_stdin_restores_stdout(capfd):
    """An unreadable stdin must not leave fd 1 redirected (it would corrupt the host process)."""
    import sys

    from hop.mcp.protocol import serve_stdio

    class Unreadable:
        def __iter__(self):
            raise OSError("not readable")

    before = sys.stdout
    assert serve_stdio(Unreadable()) == 1
    assert sys.stdout is before
    print("still visible on stdout")
    assert "still visible on stdout" in capfd.readouterr().out


def _imported_hop_file(env: dict[str, str], cwd: Path) -> str:
    probe = "import hop; print(hop.__file__)"
    r = subprocess.run(
        [sys.executable, "-c", probe], env=env, cwd=cwd, capture_output=True, text=True, timeout=30
    )
    return (r.stdout + r.stderr).strip()


def test_subprocess_runs_this_worktree(tmp_path):
    """Even when the caller's PYTHONPATH points at another checkout, the child imports this one."""
    decoy = tmp_path / "other-checkout"
    (decoy / "hop").mkdir(parents=True)
    (decoy / "hop" / "__init__.py").write_text("MARKER = 'decoy'\n")
    base = {**os.environ, "PYTHONPATH": str(decoy)}
    # control: without our fix the decoy would be imported first
    assert _imported_hop_file(base, tmp_path).startswith(str(decoy))
    got = _imported_hop_file(child_env(base), tmp_path)
    assert got == str(REPO_ROOT / "hop" / "__init__.py")
