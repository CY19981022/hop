import pytest
from test_pack_support import PW, git

from hop.pack import build_pack, render_markdown
from hop.pack.git import collect_git_state
from hop.pack.sensitive import OMITTED, is_sensitive_path, strip_sensitive_diff


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "app/.env",
        ".env.production",
        "config/prod.env",
        ".envrc",
        "certs/server.pem",
        "deploy/tls.key",
        "keystore.p12",
        "home/.ssh/config",
        "id_rsa",
        "id_ed25519",
        ".npmrc",
        ".pypirc",
        ".netrc",
        "credentials.json",
        "infra/secrets.yaml",
        "terraform.tfstate",
        "prod.tfvars",
        "svc/service-account-prod.json",
        ".aws/credentials",
        "ENV/.ENV",
    ],
)
def test_sensitive_paths(path):
    assert is_sensitive_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "src/environment.py",
        "id_rsa.pub",
        "tests/test_env.py",
        "src/keys.py",
        "a/b/c.txt",
    ],
)
def test_ordinary_paths(path):
    assert not is_sensitive_path(path)


def test_strip_sensitive_diff_keeps_header_drops_body():
    diff = (
        "diff --git a/.env b/.env\nindex 1..2\n--- a/.env\n+++ b/.env\n@@ -1 +1 @@\n-A=1\n+A=2\n"
        "diff --git a/src/x.py b/src/x.py\n--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-a\n+b\n"
    )
    out, withheld = strip_sensitive_diff(diff)
    assert withheld == [".env"]
    assert "diff --git a/.env b/.env" in out and OMITTED in out and "A=2" not in out
    assert "+b" in out


def _tracked_env_repo(repo):
    (repo / ".env").write_text("PLAIN=hello\n")
    (repo / "server.pem").write_text("pem1\n")
    git(repo, "add", ".env", "server.pem")
    git(repo, "commit", "-m", "add env")
    (repo / ".env").write_text(f"PLAIN=changed-value-xyz\nDB_PASSWORD={PW}\n")
    (repo / "server.pem").write_text("pem2-body-should-never-appear\n")
    (repo / ".env.local").write_text("UNTRACKED_SECRET_VALUE=zzz-untracked-content\n")
    (repo / "notes.txt").write_text("untracked-notes-content\n")


def test_env_like_content_never_in_state_or_pack(repo):
    _tracked_env_repo(repo)
    st = collect_git_state(repo)
    assert ".env" in st.diff and OMITTED in st.diff  # the fact that it changed is kept
    for needle in ("changed-value-xyz", PW, "pem2-body-should-never-appear"):
        assert needle not in st.diff
    paths = {s.path for s in st.status}
    assert {".env.local", "notes.txt"} <= paths  # untracked: listed by path only


def test_untracked_content_never_in_pack_and_marked_path_only(repo):
    _tracked_env_repo(repo)
    pack = build_pack(repo)
    blob = str(pack.to_dict()) + render_markdown(pack)
    for needle in ("zzz-untracked-content", "untracked-notes-content", "changed-value-xyz", PW):
        assert needle not in blob
    md = render_markdown(pack)
    assert ".env.local" in md and "path only; content not included" in md
    assert "sensitive file; content withheld" in md


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
        "config/.env.example",
        "deploy/prod.env.sample",
        "infra/prod.tfvars.example",
        ".ENV.EXAMPLE",
    ],
)
def test_env_templates_are_not_sensitive(path):
    assert not is_sensitive_path(path)


@pytest.mark.parametrize(
    "path", [".env", ".env.production", ".env.local", "prod.env", "prod.tfvars", ".env.example.bak"]
)
def test_real_env_files_stay_sensitive(path):
    assert is_sensitive_path(path)


def test_template_inside_credential_dir_is_still_sensitive():
    assert is_sensitive_path(".ssh/.env.example")


def test_env_example_content_enters_pack_but_is_redacted(repo):
    (repo / ".env.example").write_text("API_URL=https://example.invalid\n")
    (repo / ".env").write_text("X=1\n")
    git(repo, "add", ".env.example", ".env")
    git(repo, "commit", "-m", "env")
    (repo / ".env.example").write_text(
        "API_URL=https://api.example.invalid\nDATABASE_" + "PASSWORD=hunter2hunter2\n"
    )
    (repo / ".env").write_text("X=real-env-body-zzz\n")
    pack = build_pack(repo)
    diff = pack.git.diff
    assert "API_URL=https://api.example.invalid" in diff  # template: content is included ...
    assert (
        "hunter2hunter2" not in diff and "[REDACTED:secret-assignment]" in diff
    )  # ... but redacted
    assert "real-env-body-zzz" not in diff and OMITTED in diff  # real .env: withheld
