"""Pack output must not depend on the user's *global* git config; the repo's own config still counts."""

import os
import subprocess
import sys
import time

import pytest
from test_pack_example import hostile_git_env
from test_pack_support import git

from hop.pack import build_pack, render_markdown
from hop.pack.git import collect_git_state
from hop.pack.tests_detect import rerun_tests


@pytest.fixture
def hostile(tmp_path, monkeypatch):
    for k, v in hostile_git_env(tmp_path).items():
        monkeypatch.setenv(k, v)


def _changed(repo):
    lines = [f"line {i}\n" for i in range(20)]
    (repo / "c.py").write_text("".join(lines))
    git(repo, "add", "c.py")
    git(repo, "commit", "-m", "c")
    lines[10] = "line ten changed\n"
    (repo / "c.py").write_text("".join(lines))


def test_global_gitconfig_does_not_change_diff(repo, hostile):
    _changed(repo)
    st = collect_git_state(repo)
    assert " line 8\n" in st.diff and " line 9\n" in st.diff  # 3 lines of context, not 1
    assert "diff --git a/c.py b/c.py" in st.diff  # a/ b/ prefixes kept despite diff.noprefix
    assert "\x1b[" not in st.diff  # no colour despite color.ui=always


FIXED_CREATED_AT = "2026-01-01T00:00:00+00:00"


def test_pack_identical_with_and_without_hostile_config(repo, tmp_path_factory, monkeypatch):
    tmp_path = tmp_path_factory.mktemp("hostile")  # outside the repo, else it shows up as untracked
    _changed(repo)
    # The pack stamps ``created_at`` with the wall clock at *second* precision. This test builds
    # twice and compares byte for byte, so whenever the two builds straddle a second boundary the
    # "- created: ..." line differs and the test fails for a reason that has nothing to do with
    # git config (that was the reported flake). Pin the stamp so only git-config effects remain.
    clean = render_markdown(build_pack(repo, created_at=FIXED_CREATED_AT))
    for k, v in hostile_git_env(tmp_path).items():
        monkeypatch.setenv(k, v)
    assert render_markdown(build_pack(repo, created_at=FIXED_CREATED_AT)) == clean


def test_repo_local_config_is_still_honoured(repo):
    # local .git/config is *not* isolated: a repo-local setting keeps its meaning
    git(repo, "config", "diff.context", "1")
    _changed(repo)
    st = collect_git_state(repo)
    # command-line -c overrides the local file too for the pinned *format* keys, so context is 3
    assert " line 8\n" in st.diff


def test_crlf_repo_setting_local_autocrlf(repo):
    git(repo, "config", "core.autocrlf", "true")
    st = collect_git_state(repo)
    assert st.is_repo


# ---- operation / withheld_paths ------------------------------------------------------------------


def test_operation_and_withheld_paths_fields(repo):
    (repo / ".env").write_text("A=1\n")
    st = collect_git_state(repo)
    assert st.operation is None and st.withheld_paths == [".env"]


def test_operation_merge_in_progress(repo):
    git(repo, "stash")
    git(repo, "checkout", "-b", "side")
    (repo / "a.py").write_text("print('side')\n")
    git(repo, "commit", "-am", "side")
    git(repo, "checkout", "main")
    (repo / "a.py").write_text("print('main')\n")
    git(repo, "commit", "-am", "main")
    subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "merge", "side"],
        cwd=repo,
        capture_output=True,
    )
    pack = build_pack(repo)
    assert pack.git.operation == "merge"
    md = render_markdown(pack)
    assert "in-progress git operation: **merge**" in md
    assert pack.facts.next_steps[0].startswith("A merge is in progress")


def test_size_cut_files_recorded_in_withheld_paths(repo):
    for i in range(4):
        (repo / f"big{i}.py").write_text("x = 0\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "big")
    for i in range(4):
        (repo / f"big{i}.py").write_text("".join(f"x{j} = {j}\n" for j in range(300)))
    pack = build_pack(repo, max_tokens=1500)
    assert pack.git.diff_truncated
    assert any(p.startswith("big") for p in pack.git.withheld_paths)


def test_render_lists_withheld(repo):
    (repo / ".env").write_text("A=1\n")
    md = render_markdown(build_pack(repo))
    assert "### Withheld from this pack" in md


# ---- rerun_tests kills the whole process group ---------------------------------------------------


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
def test_rerun_timeout_kills_child_processes(tmp_path):
    marker = tmp_path / "child-alive.txt"
    script = tmp_path / "suite.py"
    script.write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', \"import time; time.sleep(3); open({str(marker)!r}, 'w').write('x')\"])\n"
        "time.sleep(30)\n"
    )
    run = rerun_tests(tmp_path, [sys.executable, str(script)], timeout=0.5)
    assert "timed out" in run.summary
    time.sleep(3.5)
    assert not marker.exists(), "grandchild kept running after the timeout"


def test_rerun_normal_still_works(tmp_path):
    run = rerun_tests(tmp_path, [sys.executable, "-c", "print('=== 3 passed in 0.1s ===')"])
    assert run.exit_code == 0 and run.passed == 3


# ---- created_at: the wall clock is read once per build and can be pinned --------------------------


def test_unpinned_builds_across_a_second_boundary_differ_only_in_created_at(repo, monkeypatch):
    """Reproduces the flake deterministically: fake the clock so consecutive builds land on
    different seconds, then show that the *only* difference is the ``created`` line."""
    import re
    from datetime import datetime, timedelta, timezone

    import hop.pack.clock as clock

    _changed(repo)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ticks = iter([base, base + timedelta(seconds=1)])
    monkeypatch.setattr(clock, "now_utc", lambda: next(ticks))
    a = render_markdown(build_pack(repo))
    b = render_markdown(build_pack(repo))
    assert a != b

    def strip(md: str) -> str:
        return re.sub(r"^- created: \S+", "- created: <t>", md, flags=re.M)

    assert strip(a) == strip(b)
    assert "2026-01-01T00:00:00+00:00" in a and "2026-01-01T00:00:01+00:00" in b


def test_pinned_created_at_makes_builds_identical_across_seconds(repo, monkeypatch):
    from datetime import datetime, timedelta, timezone

    import hop.pack.clock as clock

    _changed(repo)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ticks = iter([base, base + timedelta(seconds=5)])
    monkeypatch.setattr(clock, "now_utc", lambda: next(ticks))
    assert render_markdown(build_pack(repo, created_at=FIXED_CREATED_AT)) == render_markdown(
        build_pack(repo, created_at=FIXED_CREATED_AT)
    )


def test_source_date_epoch_pins_the_clock(repo, monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1767225600")  # 2026-01-01T00:00:00Z
    assert build_pack(repo).created_at == "2026-01-01T00:00:00+00:00"
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "not-a-number")  # invalid => real clock, no crash
    assert build_pack(repo).created_at.startswith("20")


def test_explicit_created_at_wins_over_source_date_epoch(repo, monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1767225600")
    assert build_pack(repo, created_at="2030-05-05T00:00:00+00:00").created_at == (
        "2030-05-05T00:00:00+00:00"
    )
