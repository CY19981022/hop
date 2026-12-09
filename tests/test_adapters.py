from pathlib import Path

import pytest

from hop.adapters import Adapter, adapter_names, all_adapters, get_adapter
from hop.model import AGENT_NAMES

CWD = Path("/tmp")


def test_all_agents_registered():
    assert set(adapter_names()) == set(AGENT_NAMES) == {"claude", "codex", "gemini", "opencode"}


def test_adapters_satisfy_protocol():
    for ad in all_adapters():
        assert isinstance(ad, Adapter)
        assert ad.name and ad.display_name


def test_unknown_agent():
    with pytest.raises(KeyError):
        get_adapter("nope")


@pytest.mark.parametrize("name", sorted(AGENT_NAMES))
def test_stubs_raise_not_implemented(name):
    ad = get_adapter(name)
    if ad.implemented:  # an owner replaced the stub; this test no longer applies
        pytest.skip("adapter implemented")
    with pytest.raises(NotImplementedError):
        ad.list_sessions(CWD)
    with pytest.raises(NotImplementedError):
        ad.load("x")


# the adapter's own default-root equivalent inside its fixture "home" (tests/fixtures/<agent>/home)
FIXTURE_ROOT = {
    "claude": ".claude/projects",
    "codex": ".codex/sessions",
    "gemini": ".gemini/tmp",
    "opencode": ".local/share/opencode",
}


def _xfail_empty(name: str, reason: str):
    return pytest.param(name, marks=pytest.mark.xfail(strict=True, reason=reason))


# adapters known to still treat an empty dir as "detected" (must be fixed by their owner)
EMPTY_DIR_BUGS: dict[str, str] = {}


@pytest.mark.parametrize("name", sorted(AGENT_NAMES))
def test_detect_missing_root_is_false(name, tmp_path):
    assert get_adapter(name, root=tmp_path / "missing").detect() is False


@pytest.mark.parametrize("name", sorted(AGENT_NAMES))
def test_detect_fixture_root_is_true(name, fixtures):
    root = fixtures / name / "home" / FIXTURE_ROOT[name]
    assert root.is_dir()
    assert get_adapter(name, root=root).detect() is True


@pytest.mark.parametrize(
    "name",
    [_xfail_empty(n, EMPTY_DIR_BUGS[n]) if n in EMPTY_DIR_BUGS else n for n in sorted(AGENT_NAMES)],
)
def test_detect_empty_dir_is_false(name, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert get_adapter(name, root=empty).detect() is False


@pytest.mark.parametrize("name", sorted(AGENT_NAMES))
def test_launch_argv_carries_pack_path(name, tmp_path):
    pack = tmp_path / "pack.md"
    argv = get_adapter(name).launch(pack, tmp_path)
    assert argv[0] == get_adapter(name).binary
    assert any(str(pack) in a for a in argv)


def test_default_roots_honour_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "c"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "x"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "d"))
    assert get_adapter("claude").root == tmp_path / "c" / "projects"
    assert get_adapter("codex").root == tmp_path / "x" / "sessions"
    assert get_adapter("opencode").root == tmp_path / "d" / "opencode"
