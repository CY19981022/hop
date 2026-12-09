"""Static checks on the shipped skill / command files. Module G."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from hop.mcp.install import DATA_DIR
from hop.mcp.tools import TOOLS

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
AGENT_NAMES = {"claude", "codex", "gemini", "opencode"}


def payload_files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*") if p.is_file() and p.name != "README.md")


def test_data_mirror_matches_skills_tree():
    src = {p.relative_to(SKILLS): p.read_bytes() for p in payload_files(SKILLS)}
    mirror = {p.relative_to(DATA_DIR): p.read_bytes() for p in payload_files(DATA_DIR)}
    assert set(src) == set(mirror), "skills/ and hop/mcp/data/ list different files"
    drift = [str(k) for k in src if src[k] != mirror[k]]
    assert not drift, f"out of sync (copy skills/ -> hop/mcp/data/): {drift}"


def frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, f"{path} has no YAML frontmatter"
    out = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip()
    return out


def test_skill_md_frontmatter():
    fm = frontmatter(SKILLS / "hop/SKILL.md")
    assert fm["name"] == "hop"
    assert len(fm["description"]) > 40 and len(fm["description"]) < 1024


@pytest.mark.parametrize(
    "rel",
    ["claude/commands/handoff.md", "codex/prompts/handoff.md", "opencode/command/handoff.md"],
)
def test_markdown_commands_have_description_and_arguments(rel):
    path = SKILLS / rel
    assert frontmatter(path)["description"]
    assert "$ARGUMENTS" in path.read_text(encoding="utf-8")


def test_gemini_extension_files():
    manifest = json.loads((SKILLS / "gemini/gemini-extension.json").read_text())
    assert manifest["name"] == "hop" and manifest["version"]
    assert manifest["mcpServers"]["hop"]["args"] == ["mcp"]
    assert (SKILLS / "gemini" / manifest["contextFileName"]).is_file()
    toml = (SKILLS / "gemini/commands/handoff.toml").read_text(encoding="utf-8")
    assert "{{args}}" in toml and toml.startswith("description = ")
    if sys.version_info >= (3, 11):
        import tomllib

        data = tomllib.loads(toml)
        assert data["description"] and "hop_pack" in data["prompt"]


def all_text() -> dict[Path, str]:
    return {p: p.read_text(encoding="utf-8") for p in payload_files(SKILLS)}


def test_only_real_tool_names_are_referenced():
    known = set(TOOLS)
    for path, text in all_text().items():
        for name in set(re.findall(r"\bhop_[a-z_]+\b", text)):
            assert name in known, f"{path} mentions unknown tool {name}"


def test_referenced_cli_flags_exist():
    """Every `hop <cmd> ...` example in the files must parse with the real CLI parser."""
    from hop.cli import build_parser

    parser = build_parser()
    pattern = re.compile(r"`(hop (?:pack|resume) [^`]*)`")
    seen = 0
    for _path, text in all_text().items():
        for cmd in pattern.findall(text):
            argv = [a for a in cmd.split()[1:] if "<" not in a and "..." not in a]
            argv = [a for a in argv if not a.startswith("(")]
            # drop flags whose value was a <placeholder> that we removed above
            cleaned: list[str] = []
            for i, a in enumerate(argv):
                if a in {"--to", "--from"} and (i + 1 >= len(argv) or argv[i + 1].startswith("-")):
                    cleaned.append(a)
                    cleaned.append("codex")
                else:
                    cleaned.append(a)
            if cleaned[0] == "resume" and "--to" not in cleaned:
                cleaned += ["--to", "codex"]
            parser.parse_args(cleaned)
            seen += 1
    assert seen >= 5


def test_files_never_disable_redaction_and_commands_suggest_dry_run():
    for path, text in all_text().items():
        assert "--no-redact" not in text, path
        if path.name in {"handoff.md", "handoff.toml"}:
            assert "--dry-run" in text, path


def test_agent_snippets_mention_correct_own_agent():
    assert "--from codex" in (SKILLS / "codex/AGENTS.snippet.md").read_text()
    assert "--from opencode" in (SKILLS / "opencode/AGENTS.snippet.md").read_text()
    assert "--from gemini" in (SKILLS / "gemini/GEMINI.md").read_text()
    assert "`claude`, `codex`, `gemini`, `opencode`" in (SKILLS / "hop/SKILL.md").read_text()
