import json

import jsonschema

from hop.model import Message, Session
from hop.pack import build_pack, render_markdown, write_pack

SCHEMA = json.loads(
    (
        __import__("pathlib").Path(__file__).parent.parent / "schemas" / "handoff-pack.schema.json"
    ).read_text()
)


def test_build_repo_only_pack(repo):
    pack = build_pack(repo)
    assert pack.git.is_repo and pack.source_agent is None
    assert any("repo state only" in w for w in pack.warnings)
    jsonschema.validate(pack.to_dict(), SCHEMA)


def test_build_with_session_redacts_and_renders(repo):
    s = Session(agent="claude", session_id="sid-1", cwd=str(repo))
    s.messages = [
        Message(role="user", text="Fix the parser"),
        Message(role="assistant", text="env says DATABASE_PASSWORD=hunter2hunter2"),
    ]
    pack = build_pack(repo, s, target="codex")
    assert pack.facts.goal == "Fix the parser"
    assert pack.source_agent == "claude" and pack.target_agent == "codex"
    md = render_markdown(pack)
    assert "hunter2hunter2" not in md and "[REDACTED:secret-assignment]" in md
    assert "## Repo state (verified)" in md and "a.py" in md and "claude → codex" in md
    jsonschema.validate(pack.to_dict(), SCHEMA)


def test_no_redact_flag_keeps_text(repo):
    s = Session(agent="claude", session_id="x")
    s.messages = [Message(role="user", text="DATABASE_PASSWORD=hunter2hunter2")]
    assert "hunter2hunter2" in render_markdown(build_pack(repo, s, redact=False))


def test_write_pack_files(repo, tmp_path):
    md, js = write_pack(build_pack(repo), tmp_path / "out")
    assert md.suffix == ".md" and js.suffix == ".json"
    assert json.loads(js.read_text())["schema_version"] == "0.1"
    assert md.read_text().startswith("# Hop handoff pack")


def test_render_non_repo(tmp_path):
    md = render_markdown(build_pack(tmp_path))
    assert "not a git repository" in md


def test_pack_dir_is_self_ignored(repo):
    import subprocess

    write_pack(build_pack(repo), repo / ".hop")
    out = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True
    ).stdout
    assert ".hop" not in out
