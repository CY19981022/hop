"""Wrong-project guard for sessions (contract, module A)."""

import argparse
import subprocess
from pathlib import Path

import hop.commands._common as common
from hop.model import HandoffPack, Session, SessionRef, UserTurn


def _repo(p: Path) -> Path:
    p.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(p)], check=True)
    return p


class _Fake:
    display_name = "Fake"

    def __init__(self, cwd):
        self.cwd = str(cwd)

    def list_sessions(self, cwd):
        return [SessionRef(agent="claude", session_id="s1", cwd=self.cwd)]

    def load(self, sid):
        return Session(agent="claude", session_id=sid, cwd=self.cwd)


def _args(cwd, **kw):
    d = {"cwd": cwd, "source": "claude", "session_id": "s1", "no_session": False, "force": False}
    d.update(kw)
    return argparse.Namespace(**d)


def test_session_from_another_project_is_refused(tmp_path, monkeypatch, capsys):
    a, b = _repo(tmp_path / "A"), _repo(tmp_path / "B")
    monkeypatch.setattr(common, "get_adapter", lambda name: _Fake(a))
    session, rc = common.load_source_session(_args(b))
    assert session is None and rc == common.EXIT_ERROR
    e = capsys.readouterr().err
    assert str(a) in e and str(b.resolve()) in e and "--force" in e


def test_force_overrides_the_project_guard_with_a_warning(tmp_path, monkeypatch, capsys):
    a, b = _repo(tmp_path / "A"), _repo(tmp_path / "B")
    monkeypatch.setattr(common, "get_adapter", lambda name: _Fake(a))
    session, rc = common.load_source_session(_args(b, force=True))
    assert rc is None and session.cwd == str(a)
    e = capsys.readouterr().err
    assert "warning" in e and "--force" in e and str(a) in e


def test_subdirectory_of_the_same_repo_is_the_same_project(tmp_path, monkeypatch):
    a = _repo(tmp_path / "A")
    (a / "pkg").mkdir()
    monkeypatch.setattr(common, "get_adapter", lambda name: _Fake(a / "pkg"))
    session, rc = common.load_source_session(_args(a))
    assert rc is None and session is not None


def test_same_project_rules(tmp_path):
    a, b = _repo(tmp_path / "A"), _repo(tmp_path / "B")
    assert common.same_project(None, b) and common.same_project("", b)
    assert common.same_project(a, a / ".") and not common.same_project(a, b)
    assert not common.same_project(tmp_path / "gone", b)  # missing dir: compared by path


def test_parent_pack_and_latest_instruction_round_trip():
    p = HandoffPack(
        parent_pack=".hop/pack-1.json", latest_instruction=UserTurn(turn=3, text="stop")
    )
    q = HandoffPack.from_dict(p.to_dict())
    assert q.parent_pack == ".hop/pack-1.json" and q.latest_instruction == UserTurn(3, "stop")
    assert HandoffPack.from_dict(HandoffPack().to_dict()).latest_instruction is None
