"""Network-use audit of agent logs (contamination check); deterministic, no model calls."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench.audit import audit_dir, render, web_calls


def _tool(tool, inp, out="ok"):
    return json.dumps(
        {
            "type": "tool_use",
            "part": {"type": "tool", "tool": tool, "state": {"input": inp, "output": out}},
        }
    )


def test_web_calls_finds_web_tools_and_network_commands(tmp_path):
    log = tmp_path / "a.log.jsonl"
    log.write_text(
        "\n".join(
            [
                _tool("bash", {"command": "pytest -q"}),
                _tool("websearch", {"query": "task answer"}),
                _tool("webfetch", {"url": "https://example.invalid/x"}),
                _tool("bash", {"command": "curl -s https://example.invalid | head"}),
                _tool("bash", {"command": "git ls-remote https://example.invalid/r.git"}),
                _tool("bash", {"command": "git status && git diff"}),
                _tool("read", {"filePath": "README.md"}),
                "not json",
            ]
        )
    )
    calls = web_calls(log)
    assert [c["tool"] for c in calls] == ["websearch", "webfetch", "bash", "bash"]


def test_audit_dir_and_render(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "t01.none.r0.log.jsonl").write_text(_tool("websearch", {"query": "q"}))
    (logs / "t01.hop.r0.log.jsonl").write_text(_tool("bash", {"command": "ls"}))
    rep = audit_dir(tmp_path)
    assert list(rep) == ["t01.none.r0"]
    text = render(rep, 2)
    assert text.startswith("1/2 run logs without network tool calls") and "websearch: q" in text
