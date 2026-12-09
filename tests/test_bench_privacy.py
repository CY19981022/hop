"""Results must be shareable: no machine-specific home paths; agent runs are sandboxed."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bench import agents, logstore  # noqa: E402
from bench.privacy import WEB_OUTPUT_PLACEHOLDER, scrub, scrub_tree, strip_web_outputs  # noqa: E402

RESULTS = ROOT / "bench" / "results"
TEXT = {".json", ".jsonl", ".md", ".txt", ".diff"}


def _result_texts():
    """(label, text) for every text result: plain files (summaries, results.*) and members of logs.tar.gz."""
    for f in sorted(RESULTS.rglob("*")):
        if not f.is_file():
            continue
        if f.name == "logs.tar.gz":
            for name, data in logstore.read_logs(f.parent).items():
                if Path(name).suffix in TEXT:
                    yield f"{f.relative_to(ROOT)}::{name}", data.decode("utf-8")
        elif f.suffix in TEXT:
            yield str(f.relative_to(ROOT)), f.read_text(encoding="utf-8")


def test_scrub_collapses_home_directories():
    assert scrub("/home/box/.local/share/uv/python/x.py:90:") == "~/.local/share/uv/python/x.py:90:"
    assert scrub('{"p": "/Users/alice/proj", "q": "/home/bob"}') == '{"p": "~/proj", "q": "~"}'
    assert scrub("cd /root && ls /root/x") == "cd ~ && ls ~/x"
    assert (
        scrub("/tmp/hopbench-x /workspace/hop") == "/tmp/hopbench-x /workspace/hop"
    )  # not machine-private
    assert scrub("===/root===") == "===~==="
    assert scrub("/rootfs stays") == "/rootfs stays"
    assert scrub("no paths here") == "no paths here"


def test_scrub_tree_rewrites_only_text_results(tmp_path):
    (tmp_path / "a.json").write_text('{"p": "/home/box/x"}')
    (tmp_path / "b.bin").write_bytes(b"/home/box/\xff")
    assert scrub_tree(tmp_path) == 1
    assert (tmp_path / "a.json").read_text() == '{"p": "~/x"}'
    assert scrub_tree(tmp_path) == 0  # idempotent


def test_committed_results_contain_no_home_paths():
    bad = []
    for label, text in _result_texts():
        if re.search(r"/home/(?!dev\b)[^/\s\"']+|/Users/|/root\b", text):
            bad.append(label)
    assert not bad, f"unscrubbed machine paths in: {bad[:5]} (run: python -m bench scrub <dir>)"


def test_scrub_replaces_email_addresses():
    assert scrub("Email: mailto:jane.doe+x@uni.example.edu, ok") == "Email: mailto:[email], ok"
    assert scrub('{"a": "x@y.org"}') == '{"a": "[email]"}'
    assert scrub("ab@c.dede@c.de") == "[email]"  # glued duplicates from scraped pages
    assert scrub("x[email]@vols.example.edu y") == "x[email] y"  # leftover of a partial scrub
    assert scrub(r"text\nann@lab.example.org") == r"text\n[email]"  # right after a JSON escape
    # not addresses: JSON-escaped decorators, diff lines, package pins, bare handles
    for keep in (
        r"\n@pytest.mark.parametrize",
        "+@pytest.mark.parametrize",
        r"\n+@pytest.fixture",
        "@lru_cache",
        "pkg@1.2.3",
        "a@b",
        "@user",
    ):
        assert scrub(keep) == keep
    assert scrub(scrub("me@x.org /home/bob/a")) == "[email] ~/a"


def test_committed_results_contain_no_email_addresses():
    # deliberately broader than the scrubber; only escaped/diff decorators are tolerated
    broad = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
    bad = []
    for label, text in _result_texts():
        for m in broad.finditer(text):
            local, _, domain = m.group().partition("@")
            if local in ("n", "n+", "+", "t") or not re.search(r"\.[A-Za-z]{2,}$", domain):
                continue  # "\\n@pytest.mark.x", "+@decorator", "pkg@1.2.3"
            if domain.startswith("pytest."):
                continue
            bad.append(f"{label}: {m.group()[:3]}...")
    assert not bad, (
        f"e-mail addresses in results: {bad[:5]} (run: python -m bench scrub bench/results)"
    )


def _ev(tool, inp, out):
    import json

    return json.dumps(
        {
            "type": "tool_use",
            "part": {"type": "tool", "tool": tool, "state": {"input": inp, "output": out}},
        }
    )


def test_strip_web_outputs_keeps_the_call_drops_the_content():
    import json

    log = "\n".join(
        [
            _ev("webfetch", {"url": "https://example.invalid/p"}, "Jane Roe, jane@example.invalid"),
            _ev("bash", {"command": "curl -s https://example.invalid"}, "<html>page</html>"),
            _ev("bash", {"command": "python dump_db.py"}, '{"search_id": "s1", "results": []}'),
            _ev("bash", {"command": "pytest -q"}, "3 passed"),
            "not json",
        ]
    )
    lines = strip_web_outputs(log).split("\n")
    states = [json.loads(x)["part"]["state"] for x in lines[:4]]
    assert [st["output"] for st in states[:3]] == [WEB_OUTPUT_PLACEHOLDER] * 3
    assert states[0]["input"]["url"] == "https://example.invalid/p"  # the audit still sees the call
    assert states[3]["output"] == "3 passed" and lines[4] == "not json"
    assert strip_web_outputs(strip_web_outputs(log)) == strip_web_outputs(log)


def test_committed_logs_contain_no_web_page_content():
    marks = re.compile(r"search_id|Skip to content|<!DOCTYPE html", re.IGNORECASE)
    texts = list(_result_texts())
    assert any(label.endswith(".log.jsonl") and "logs.tar.gz::" in label for label, _ in texts), (
        "expected committed run logs inside logs.tar.gz"
    )
    bad = [label for label, text in texts if label.endswith(".log.jsonl") and marks.search(text)]
    assert not bad, (
        f"fetched web content in run logs: {bad[:5]} (run: python -m bench scrub bench/results)"
    )


def test_sandbox_argv_exposes_only_what_the_agent_needs(tmp_path):
    work, home = tmp_path / "w", tmp_path / "h"
    argv = agents.sandbox_argv(work, str(home), ["/opt/tool", "/opt/tool"])
    joined = " ".join(argv)
    assert argv[0] == "bwrap" and "--die-with-parent" in argv and "--unshare-pid" in argv
    assert "--tmpfs /tmp" in joined  # other runs' work dirs and reference solutions are invisible
    assert joined.count("--ro-bind /opt/tool /opt/tool") == 1  # de-duplicated, read-only
    assert f"--bind {work} {work}" in joined and f"--bind {home} {home}" in joined
    assert "/home" not in joined.replace(str(tmp_path), "")  # user home is never mounted
    assert "--bind / " not in joined and "--ro-bind / " not in joined


def test_opencode_agent_refuses_to_run_unsandboxed_by_accident(monkeypatch, tmp_path):
    fake = tmp_path / "opencode"
    fake.write_text("#!/bin/sh\n")
    monkeypatch.setattr(agents.shutil, "which", lambda name: None)
    ok, why = agents.OpenCodeAgent(binary=str(fake), sandbox=True).available()
    assert not ok and "bwrap" in why
    assert agents.OpenCodeAgent(binary=str(fake), sandbox=False).available()[0]
    monkeypatch.setenv("HOP_BENCH_NO_SANDBOX", "1")
    assert agents.OpenCodeAgent(binary=str(fake)).sandbox is False
    monkeypatch.delenv("HOP_BENCH_NO_SANDBOX")
    assert agents.OpenCodeAgent(binary=str(fake)).sandbox is True


def test_python_roots_are_existing_dirs():
    roots = agents._python_roots()
    assert roots and all(Path(r).is_dir() for r in roots)


def test_v1_raw_results_are_removed_but_summarised():
    # the contaminated, superseded first run is gone from the repo; README keeps a text summary
    assert not (RESULTS / "opencode-v1").exists()
    readme = (ROOT / "bench" / "README.md").read_text(encoding="utf-8")
    assert "opencode-v1" in readme and "SUPERSEDED" in readme
    assert "raw files removed" in readme
