import json
import subprocess
import sys

import pytest

from hop.cli import main


def test_help_and_version(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert "hop 0.1" in capsys.readouterr().out
    assert main([]) == 0
    out = capsys.readouterr().out
    for cmd in ("pack", "resume", "watch", "list", "doctor", "mcp", "install-integrations"):
        assert cmd in out


def test_pack_no_session_writes_files(repo, capsys):
    assert main(["pack", "--no-session", "--cwd", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "wrote" in out
    packs = list((repo / ".hop").glob("pack-*.json"))
    assert len(packs) == 1
    assert json.loads(packs[0].read_text())["git"]["branch"] == "main"


def test_pack_stdout_json(repo, capsys):
    assert main(["pack", "--no-session", "--cwd", str(repo), "--stdout", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["schema_version"] == "0.1"


def test_pack_requires_source_or_flag(repo, capsys):
    assert main(["pack", "--cwd", str(repo)]) == 1
    assert "--from" in capsys.readouterr().err


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini", "opencode"])
def test_pack_from_stub_adapter_is_clear(repo, capsys, agent):
    from hop.adapters import get_adapter

    if get_adapter(agent).implemented:
        pytest.skip("adapter implemented")
    rc = main(["pack", "--from", agent, "--cwd", str(repo)])
    assert rc == 2
    assert "not implemented yet" in capsys.readouterr().err


def test_resume_dry_run(repo, capsys):
    rc = main(["resume", "--no-session", "--to", "codex", "--dry-run", "--cwd", str(repo)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "launch: codex" in out and ".hop" in out
    assert list((repo / ".hop").glob("*.md"))


def test_resume_missing_binary(repo, capsys, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    rc = main(["resume", "--no-session", "--to", "gemini", "--cwd", str(repo)])
    assert rc == 1
    assert "not found on PATH" in capsys.readouterr().err


def test_watch_help_exits_cleanly(capsys):
    # watch may poll for real once adapters exist; only check the help path here
    with pytest.raises(SystemExit) as e:
        main(["watch", "--help"])
    assert e.value.code == 0
    assert "--agent" in capsys.readouterr().out


def test_list_and_doctor(capsys):
    assert main(["list"]) == 0
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "claude" in out and "opencode" in out


def test_module_entry_point():
    r = subprocess.run([sys.executable, "-m", "hop", "--version"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.startswith("hop ")


def _fake_adapter(seen):
    from hop.model import SessionRef

    class Fake:
        name = "claude"
        display_name = "Fake"

        def list_sessions(self, cwd=None):
            seen.append(cwd)
            return [SessionRef(agent="claude", session_id="s1", cwd="/x", updated_at="t")]

    return Fake()


def test_list_defaults_to_current_dir(monkeypatch, tmp_path, capsys):
    import hop.commands.list as lc

    seen = []
    monkeypatch.setattr(lc, "all_adapters", lambda: [_fake_adapter(seen)])
    monkeypatch.chdir(tmp_path)
    # default is evaluated when the parser is built, i.e. inside main()
    assert main(["list"]) == 0
    assert seen == [tmp_path.resolve()] or seen == [tmp_path]
    assert "s1" in capsys.readouterr().out


def test_list_all_and_cwd_are_exclusive(monkeypatch, tmp_path, capsys):
    import hop.commands.list as lc

    seen = []
    monkeypatch.setattr(lc, "all_adapters", lambda: [_fake_adapter(seen)])
    assert main(["list", "--all"]) == 0
    assert seen == [None]
    assert main(["list", "--cwd", str(tmp_path)]) == 0
    assert seen[-1] == tmp_path
    with pytest.raises(SystemExit) as e:
        main(["list", "--all", "--cwd", str(tmp_path)])
    assert e.value.code == 2
    assert "not allowed with" in capsys.readouterr().err


@pytest.mark.parametrize("fmt", ["md", "json", "both"])
def test_pack_without_stdout_prints_both_paths(repo, capsys, fmt):
    assert main(["pack", "--no-session", "--cwd", str(repo), "--format", fmt]) == 0
    out = capsys.readouterr().out
    md = list((repo / ".hop").glob("pack-*.md"))
    js = list((repo / ".hop").glob("pack-*.json"))
    assert len(md) == 1 and len(js) == 1
    assert f"wrote {md[0]}" in out and f"wrote {js[0]}" in out


def test_pack_stdout_format_json_vs_md(repo, capsys):
    assert main(["pack", "--no-session", "--cwd", str(repo), "--stdout", "--format", "json"]) == 0
    json.loads(capsys.readouterr().out)
    assert main(["pack", "--no-session", "--cwd", str(repo), "--stdout", "--format", "md"]) == 0
    assert capsys.readouterr().out.startswith("#")
    assert not list((repo / ".hop").glob("pack-*"))


@pytest.mark.parametrize(
    "argv",
    [
        ["pack", "--no-session"],
        ["resume", "--dry-run", "--no-session", "--to", "codex"],
        ["watch", "--agent", "claude", "--once", "--on-limit", "pack"],
    ],
    ids=["pack", "resume-dry-run", "watch"],
)
def test_missing_cwd_is_a_clear_error_and_creates_nothing(argv, tmp_path, capsys):
    missing = tmp_path / "nope" / "deeper"
    rc = main([*argv, "--cwd", str(missing)])
    assert rc == 1
    assert f"hop: --cwd {missing}: not a directory" in capsys.readouterr().err
    assert not (tmp_path / "nope").exists()


def test_cwd_that_is_a_file_is_rejected(tmp_path, capsys):
    f = tmp_path / "afile"
    f.write_text("x")
    assert main(["pack", "--no-session", "--cwd", str(f)]) == 1
    assert f"hop: --cwd {f}: not a directory" in capsys.readouterr().err


def test_missing_cwd_allowed_where_it_is_only_a_session_key(tmp_path, capsys):
    """list --cwd filters sessions; pack --out/--stdout may name a session's recorded path."""
    missing = tmp_path / "recorded" / "project"
    assert main(["list", "--cwd", str(missing)]) == 0
    capsys.readouterr()
    rc = main(["pack", "--no-session", "--cwd", str(missing), "--stdout", "--format", "md"])
    assert "not a directory" not in capsys.readouterr().err
    assert rc != 1 or not (tmp_path / "recorded").exists()
    assert not (tmp_path / "recorded").exists()
