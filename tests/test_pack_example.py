"""The checked-in example pack (docs/examples) must stay valid, secret-free and well-formed."""

import json
import os
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from test_pack_support import PW

from hop.model import HandoffPack

ROOT = Path(__file__).parent.parent
EX = ROOT / "docs" / "examples"


def test_example_json_is_schema_valid_and_roundtrips():
    data = json.loads((EX / "handoff-pack.example.json").read_text())
    schema = json.loads((ROOT / "schemas" / "handoff-pack.schema.json").read_text())
    jsonschema.validate(data, schema)
    assert HandoffPack.from_dict(data).to_dict() == data


def test_example_markdown_is_clean_and_next_steps_first():
    md = (EX / "handoff-pack.example.md").read_text()
    for secret in ("AKIAIOSFODNN7EXAMPLE", PW, "hunter2"):
        assert secret not in md and secret not in (EX / "handoff-pack.example.json").read_text()
    heads = [ln for ln in md.splitlines() if ln.startswith("## ")]
    assert heads[0] == "## Next steps" and "## Repo state (verified)" in heads
    assert "[REDACTED:" in md


# ---- reproducibility: scripts/gen_pack_example.py -----------------------------------------------

GEN = ROOT / "scripts" / "gen_pack_example.py"

HOSTILE_GITCONFIG = (
    "[diff]\n\tcontext = 1\n\tnoprefix = true\n\tmnemonicPrefix = true\n"
    "[core]\n\tautocrlf = true\n\tquotepath = true\n"
    "[color]\n\tui = always\n\tdiff = always\n"
)


def _object_format() -> str:
    p = subprocess.run(
        ["git", "rev-parse", "--show-object-format"], capture_output=True, text=True, check=False
    )
    return p.stdout.strip() or "sha1"


needs_sha1 = pytest.mark.skipif(
    _object_format() != "sha1",
    reason="example embeds SHA-1 commit ids; other object formats differ",
)


def hostile_git_env(tmp_path: Path) -> dict[str, str]:
    """Env of a user whose global git config changes diff output (via HOME and GIT_CONFIG_GLOBAL)."""
    home = tmp_path / "hostile-home"
    home.mkdir(exist_ok=True)
    (home / ".gitconfig").write_text(HOSTILE_GITCONFIG)
    cfg = tmp_path / "hostile.gitconfig"
    cfg.write_text(HOSTILE_GITCONFIG)
    return {"HOME": str(home), "GIT_CONFIG_GLOBAL": str(cfg)}


def _run(out: Path, *extra: str, env_extra: dict[str, str] | None = None):
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run(
        [sys.executable, str(GEN), "--out", str(out), *extra],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


@needs_sha1
def test_script_regenerates_committed_example_byte_for_byte(tmp_path):
    p = _run(tmp_path / "out")
    assert p.returncode == 0, p.stderr
    for name in ("handoff-pack.example.md", "handoff-pack.example.json"):
        assert (tmp_path / "out" / name).read_bytes() == (EX / name).read_bytes(), name


@needs_sha1
def test_script_output_ignores_timezone_hash_seed_and_home(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    assert _run(a, env_extra={"TZ": "Pacific/Kiritimati", "PYTHONHASHSEED": "1"}).returncode == 0
    assert (
        _run(
            b,
            env_extra={
                "TZ": "America/New_York",
                "PYTHONHASHSEED": "2",
                "HOME": str(tmp_path / "nohome"),
            },
        ).returncode
        == 0
    )
    for name in ("handoff-pack.example.md", "handoff-pack.example.json"):
        assert (a / name).read_bytes() == (b / name).read_bytes()


def test_script_check_mode(tmp_path):
    assert _run(tmp_path / "fresh").returncode == 0
    assert _run(tmp_path / "fresh", "--check").returncode == 0
    (tmp_path / "fresh" / "handoff-pack.example.md").write_text("stale\n")
    bad = _run(tmp_path / "fresh", "--check")
    assert bad.returncode == 1 and "out of date" in bad.stdout
    assert _run(EX, "--check").returncode == 0  # committed copy is current


@needs_sha1
def test_script_output_ignores_hostile_global_git_config(tmp_path):
    out = tmp_path / "hostile-out"
    p = _run(out, env_extra=hostile_git_env(tmp_path))
    assert p.returncode == 0, p.stderr
    for name in ("handoff-pack.example.md", "handoff-pack.example.json"):
        assert (out / name).read_bytes() == (EX / name).read_bytes(), name
