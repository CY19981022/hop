from test_pack_support import git, msg

from hop.model import FileTouch, Session
from hop.pack import build_pack, render_markdown
from hop.pack.budget import TRUNC_MARK, bytes_for_tokens, estimate_tokens, select_diff
from hop.pack.git import collect_git_state


def chunk(path, lines, body="+x = 1\n"):
    return (
        f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n" + body * lines
    )


def test_estimate_tokens_scales_and_counts_cjk_heavier():
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 350) == 100
    assert estimate_tokens("中" * 100) == 100
    assert bytes_for_tokens(100) == 350


def test_small_diff_is_untouched():
    d = chunk("a.py", 3)
    sel = select_diff(d, 10_000)
    assert sel.diff == d and not sel.truncated and sel.omitted == []


def test_priority_files_survive_noise_is_dropped_first():
    d = (
        chunk("package-lock.json", 400)
        + chunk("docs/guide.md", 40)
        + chunk("src/core.py", 40)
        + chunk("vendor/lib.py", 40)
    )
    sel = select_diff(d, len(chunk("src/core.py", 40)) + len(chunk("docs/guide.md", 40)) + 50)
    assert sel.truncated
    assert "src/core.py" in sel.diff and "docs/guide.md" in sel.diff
    assert "package-lock.json" not in sel.diff and "vendor/lib.py" not in sel.diff
    assert set(sel.omitted) == {"package-lock.json", "vendor/lib.py"}


def test_session_edited_file_beats_other_source_even_if_bigger():
    d = chunk("src/small.py", 5) + chunk("src/edited.py", 60)
    budget = len(chunk("src/edited.py", 60)) + 10
    sel = select_diff(d, budget, priority=["src/edited.py"])
    assert "src/edited.py" in sel.diff and "src/small.py" not in sel.diff
    assert sel.omitted == ["src/small.py"]


def test_oversized_file_is_cut_on_a_line_boundary_with_marker():
    d = chunk("a.py", 2000)
    sel = select_diff(d, 1000)
    assert sel.truncated and sel.cut == ["a.py"]
    assert len(sel.diff.encode()) <= 1000
    assert sel.diff.endswith(TRUNC_MARK)
    assert all(ln.startswith(("+", "-", "@", "d", " ", "[")) for ln in sel.diff.splitlines())


def test_collect_uses_priority_and_cap(repo):
    for i in range(3):
        (repo / f"m{i}.py").write_text("print(1)\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "more")
    for i in range(3):
        (repo / f"m{i}.py").write_text("print(2)\n" * 80)
    st = collect_git_state(repo, max_diff_bytes=900, priority_paths=["m2.py"])
    assert st.diff_truncated and "m2.py" in st.diff


def test_redaction_happens_before_truncation(repo):
    secret = "AKIAIOSFODNN7EXAMPLE"
    (repo / "a.py").write_text("x = 1\n" * 30 + f"KEY = '{secret}'\n")
    st = collect_git_state(
        repo, max_diff_bytes=420, redact=lambda t: t.replace(secret, "[REDACTED:aws-access-key]")
    )
    assert secret not in st.diff and secret[:8] not in st.diff


def _big_repo(repo, n_files=6, lines=400):
    for i in range(n_files):
        (repo / f"mod{i}.py").write_text("v = 0\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "mods")
    for i in range(n_files):
        (repo / f"mod{i}.py").write_text("".join(f"v{j} = {j}\n" for j in range(lines)))


def test_build_respects_token_budget(repo):
    _big_repo(repo)
    s = Session(agent="claude", session_id="s")
    s.messages = [msg("user", "do the thing"), msg("assistant", "word " * 4000)]
    s.files_touched = [FileTouch("mod3.py", "edit")]
    full = build_pack(repo, s, max_tokens=0)
    small = build_pack(repo, s, max_tokens=3000)
    big_tokens = estimate_tokens(render_markdown(full))
    small_tokens = estimate_tokens(render_markdown(small))
    assert big_tokens > 6000
    assert small_tokens <= 3000
    assert "mod3.py" in small.git.diff  # the session-edited file is kept first
    assert small.git.diff_truncated
    assert small.git.withheld_paths  # files dropped/cut for size are recorded here, not in warnings
    assert not any("diff cut to fit" in w for w in small.warnings)


def test_tiny_budget_drops_diff_and_warns(repo):
    _big_repo(repo, 3, 200)
    p = build_pack(repo, max_tokens=200)
    assert p.git.diff == "" and p.git.diff_truncated
    md = render_markdown(p)
    assert "Diff omitted to respect the pack size budget" in md
    assert "diff --git" not in md
    assert any("above the requested budget" in w for w in p.warnings)


def test_default_budget_is_applied(repo):
    _big_repo(repo, 8, 3000)
    p = build_pack(repo)
    assert estimate_tokens(render_markdown(p)) <= 12_000


def test_files_touched_ordered_edits_first_and_reads_capped(repo):
    s = Session(agent="claude", session_id="s")
    s.files_touched = [FileTouch(f"r{i}.py", "read") for i in range(30)] + [
        FileTouch("a.py", "edit", 1),
        FileTouch("b.py", "edit", 5),
    ]
    p = build_pack(repo, s)
    assert [f.path for f in p.files_touched[:2]] == ["b.py", "a.py"]
    assert sum(f.action == "read" for f in p.files_touched) == 15
    assert any("less relevant entries omitted" in w for w in p.warnings)
