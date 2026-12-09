"""`hop install-integrations`: dry-run default, backups, marked blocks, temp HOME only. Module G."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hop.cli import main
from hop.mcp import install
from hop.mcp.install import BLOCK_BEGIN, BLOCK_END, InstallError, merge_block

ENV_VARS = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fake HOME; real-looking env overrides are cleared so nothing can leak to the real one."""
    h = tmp_path / "home"
    h.mkdir()
    for v in ENV_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("HOME", str(h))
    return h


def files_under(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


EXPECTED = {
    "claude": {".claude/skills/hop/SKILL.md", ".claude/commands/handoff.md"},
    "codex": {".codex/skills/hop/SKILL.md", ".codex/prompts/handoff.md", ".codex/AGENTS.md"},
    "gemini": {
        ".gemini/extensions/hop/gemini-extension.json",
        ".gemini/extensions/hop/GEMINI.md",
        ".gemini/extensions/hop/commands/handoff.toml",
    },
    "opencode": {
        ".config/opencode/skill/hop/SKILL.md",
        ".config/opencode/command/handoff.md",
        ".config/opencode/AGENTS.md",
    },
}


@pytest.mark.parametrize("agent", list(EXPECTED))
def test_dry_run_is_default_and_writes_nothing(agent, home, capsys):
    assert main(["mcp", "install-integrations", "--agent", agent]) == 0
    out = capsys.readouterr().out
    assert "dry-run: nothing written" in out and "would create" in out
    assert files_under(home) == set()
    for rel in EXPECTED[agent]:
        assert str(home / rel) in out


@pytest.mark.parametrize("agent", list(EXPECTED))
def test_apply_writes_expected_files(agent, home, capsys):
    assert main(["mcp", "install-integrations", "--agent", agent, "--apply"]) == 0
    assert files_under(home) == EXPECTED[agent]
    assert "created" in capsys.readouterr().out


def test_apply_all_and_idempotent(home, capsys):
    assert main(["mcp", "install-integrations", "--agent", "all", "--apply"]) == 0
    assert files_under(home) == set().union(*EXPECTED.values())
    capsys.readouterr()
    assert main(["mcp", "install-integrations", "--agent", "all", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "updated" not in out and "created" not in out and "backup" not in out
    assert not [p for p in home.rglob("*") if ".hop-bak-" in p.name]


def test_existing_different_file_is_backed_up(home, capsys):
    cmd = home / ".claude/commands/handoff.md"
    cmd.parent.mkdir(parents=True)
    cmd.write_text("my own handoff command\n")
    assert main(["mcp", "install-integrations", "--agent", "claude"]) == 0
    assert "existing file would be backed up first" in capsys.readouterr().out
    assert cmd.read_text() == "my own handoff command\n"  # dry-run left it alone
    assert main(["mcp", "install-integrations", "--agent", "claude", "--apply"]) == 0
    backups = list(cmd.parent.glob("handoff.md.hop-bak-*"))
    assert len(backups) == 1 and backups[0].read_text() == "my own handoff command\n"
    assert "Hand off the current coding session" in cmd.read_text()


def test_repeated_backups_do_not_overwrite(home):
    cmd = home / ".claude/commands/handoff.md"
    cmd.parent.mkdir(parents=True)
    for i in range(3):
        cmd.write_text(f"v{i}\n")
        install.apply(install.plan("claude", home, {}, home_forced=True))
    assert sorted(p.read_text() for p in cmd.parent.glob("handoff.md.hop-bak-*")) == [
        "v0\n",
        "v1\n",
        "v2\n",
    ]


def test_agents_md_block_preserves_user_content(home):
    agents = home / ".codex/AGENTS.md"
    agents.parent.mkdir(parents=True)
    agents.write_text("# My rules\n\nAlways use tabs.\n")
    assert main(["mcp", "install-integrations", "--agent", "codex", "--apply"]) == 0
    text = agents.read_text()
    assert text.startswith("# My rules\n\nAlways use tabs.\n\n")
    assert text.count(BLOCK_BEGIN) == 1 and text.count(BLOCK_END) == 1
    assert "hop_pack" in text
    assert len(list(agents.parent.glob("AGENTS.md.hop-bak-*"))) == 1
    # editing the user's part and re-running keeps their edit and replaces only the block
    agents.write_text(text.replace("Always use tabs.", "Always use spaces."))
    assert main(["mcp", "install-integrations", "--agent", "codex", "--apply"]) == 0
    again = agents.read_text()
    assert "Always use spaces." in again and again.count(BLOCK_BEGIN) == 1


def test_merge_block_variants():
    snip = "hello"
    assert merge_block("", snip) == f"{BLOCK_BEGIN}\nhello\n{BLOCK_END}\n"
    once = merge_block("top\n", snip)
    assert merge_block(once, "changed").count(BLOCK_BEGIN) == 1
    assert "changed" in merge_block(once, "changed") and "hello" not in merge_block(once, "changed")
    both = "a\n" + once + "tail\n"
    assert merge_block(both, "changed").endswith("tail\n")
    with pytest.raises(InstallError):
        merge_block(BLOCK_BEGIN + "\nno end", snip)
    with pytest.raises(InstallError):
        merge_block(BLOCK_END + "\n" + BLOCK_BEGIN, snip)


def test_refuses_symlink_destination(home, tmp_path, capsys):
    target = tmp_path / "elsewhere.md"
    target.write_text("keep me")
    link = home / ".claude/commands/handoff.md"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    assert main(["mcp", "install-integrations", "--agent", "claude", "--apply"]) == 1
    assert "symlink" in capsys.readouterr().err
    assert target.read_text() == "keep me"


def test_env_overrides_and_explicit_home(tmp_path, monkeypatch):
    real = tmp_path / "real-home"
    cfg = tmp_path / "custom-claude"
    monkeypatch.setenv("HOME", str(real))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "custom-codex"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert main(["mcp", "install-integrations", "--agent", "all", "--apply"]) == 0
    assert (cfg / "commands/handoff.md").is_file()
    assert (tmp_path / "custom-codex/prompts/handoff.md").is_file()
    assert (tmp_path / "xdg/opencode/command/handoff.md").is_file()
    assert not real.exists() or not (real / ".claude").exists()
    # an explicit --home wins over every override
    forced = tmp_path / "forced"
    assert (
        main(["mcp", "install-integrations", "--agent", "all", "--apply", "--home", str(forced)])
        == 0
    )
    assert files_under(forced) == set().union(*EXPECTED.values())


def test_apply_and_dry_run_conflict(home, capsys):
    assert main(["mcp", "install-integrations", "--agent", "claude", "--apply", "--dry-run"]) == 1
    assert files_under(home) == set()


def test_gemini_extension_is_valid_and_registers_mcp(home):
    main(["mcp", "install-integrations", "--agent", "gemini", "--apply"])
    manifest = json.loads((home / ".gemini/extensions/hop/gemini-extension.json").read_text())
    assert manifest["name"] == "hop"  # must match the directory name
    assert manifest["mcpServers"]["hop"] == {"command": "hop", "args": ["mcp"]}
    assert manifest["contextFileName"] == "GEMINI.md"


def test_unknown_agent_rejected_by_plan(home):
    with pytest.raises(InstallError):
        install.plan("emacs", home, {})
