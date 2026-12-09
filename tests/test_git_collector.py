import subprocess

from hop.pack.git import collect_git_state, parse_porcelain_v1


def test_collects_status_and_diff(repo):
    st = collect_git_state(repo)
    assert st.is_repo and st.branch == "main" and st.dirty
    assert st.head and len(st.head) == 40
    states = {(s.path, s.state, s.staged) for s in st.status}
    assert ("a.py", "modified", False) in states
    assert ("b.py", "modified", True) in states
    assert ("new.txt", "untracked", False) in states
    assert "a.py" in st.diff and "b.py" in st.diff  # staged + unstaged vs HEAD
    assert "a.py" in st.diff_stat
    assert st.recent_commits[0].subject == "initial commit"
    assert st.worktree is False


def test_not_a_repo(tmp_path):
    st = collect_git_state(tmp_path)
    assert st.is_repo is False and st.error


def test_repo_without_commits(tmp_path):
    subprocess.run(["git", "init", "-b", "trunk"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "x").write_text("1")
    st = collect_git_state(tmp_path)
    assert st.is_repo and st.head is None and st.branch == "trunk"
    assert st.status[0].state == "untracked"


def test_diff_truncation(repo):
    (repo / "a.py").write_text("x = 1\n" * 5000)
    st = collect_git_state(repo, max_diff_bytes=500)
    assert st.diff_truncated and len(st.diff.encode()) <= 500


def test_linked_worktree_detected(repo, tmp_path_factory):
    wt = tmp_path_factory.mktemp("wt") / "w"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feat", str(wt)], cwd=repo, check=True, capture_output=True
    )
    assert collect_git_state(wt).worktree is True
    assert collect_git_state(wt).branch == "feat"


def test_porcelain_rename():
    out = "R  new.py\0old.py\0 M x.py\0?? y\0"
    res = parse_porcelain_v1(out)
    assert (res[0].state, res[0].path, res[0].orig_path, res[0].staged) == (
        "renamed",
        "new.py",
        "old.py",
        True,
    )
    assert [r.path for r in res] == ["new.py", "x.py", "y"]
