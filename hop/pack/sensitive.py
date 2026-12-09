"""Sensitive-file policy: which files' *content* may never enter a pack. OWNER: module E.

Rules are name based (cheap, deterministic, no file reads). A sensitive file may still be listed
by path in ``git.status`` / ``files_touched`` - the target agent only learns that it exists - but
its diff hunks are replaced by a one-line placeholder and its content is never read by Hop.
Untracked files are never diffed at all (see docs/ARCHITECTURE.md, Contract 2).
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath

OMITTED = "[content omitted: sensitive file]"

# fnmatch patterns tested (case-insensitively) against the basename.
_NAME_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",
    ".envrc",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.ppk",
    "*.asc",
    "*.gpg",
    "*.kdbx",
    "id_rsa",
    "id_rsa.*",
    "id_dsa",
    "id_dsa.*",
    "id_ecdsa",
    "id_ecdsa.*",
    "id_ed25519",
    "id_ed25519.*",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "_netrc",
    ".git-credentials",
    ".htpasswd",
    ".pgpass",
    ".dockercfg",
    "credentials",
    "credentials.*",
    "secrets",
    "secrets.*",
    "*.secret",
    "*.secrets",
    "*secret*.json",
    "*secret*.yaml",
    "*secret*.yml",
    "service-account*.json",
    "*.tfvars",
    "*.tfstate",
    "*.tfstate.*",
    "kubeconfig",
    "*.kubeconfig",
    "terraform.rc",
    ".terraformrc",
)
# Templates / samples are documentation, not secrets (their content still goes through redaction).
_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")
_TEMPLATE_OK = ("env", "tfvars")  # families for which the suffixes above mean "template"
# Public halves of key pairs are not secret.
_PUBLIC_SUFFIXES = (".pub",)
# Path segments (directories) that hold credentials.
_DIR_PARTS = {".ssh", ".gnupg", ".aws", ".kube", ".azure"}


def is_template_name(name: str) -> bool:
    """``.env.example``, ``config.env.sample``, ``prod.tfvars.template``, ``.env.dist`` ..."""
    low = name.lower()
    stem, dot, suffix = low.rpartition(".")
    if not dot or f".{suffix}" not in _TEMPLATE_SUFFIXES:
        return False
    core = stem.lstrip(".")
    return core in ("env",) or core.endswith(".env") or any(core.endswith(f) for f in _TEMPLATE_OK)


def is_sensitive_path(path: str) -> bool:
    """True if the *content* of ``path`` must never be put in a pack."""
    p = PurePosixPath(path.replace("\\", "/"))
    name = p.name.lower()
    if not name or name.endswith(_PUBLIC_SUFFIXES):
        return False
    if any(part in _DIR_PARTS for part in p.parts[:-1]):
        return True
    if is_template_name(name):  # a credential *directory* still wins over "template"
        return False
    return any(fnmatch.fnmatchcase(name, pat) for pat in _NAME_PATTERNS)


_DIFF_HEADER = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def split_diff(diff: str) -> list[tuple[str, str]]:
    """Split a unified diff into ``(header_line, chunk)`` per file (chunk includes the header)."""
    chunks: list[tuple[str, list[str]]] = []
    for line in diff.splitlines(keepends=True):
        if line.startswith("diff --git "):
            chunks.append((line.rstrip("\n"), [line]))
        elif chunks:
            chunks[-1][1].append(line)
        else:  # preamble before the first header (should not happen) - keep as its own chunk
            chunks.append(("", [line]))
    return [(h, "".join(parts)) for h, parts in chunks]


def diff_paths(header: str) -> tuple[str, ...]:
    """Paths named on a ``diff --git a/X b/Y`` header line (old and new side)."""
    m = _DIFF_HEADER.match(header)
    if not m:
        return ()
    a, b = m.group(1), m.group(2)
    return (a,) if a == b else (a, b)


def strip_sensitive_diff(diff: str) -> tuple[str, list[str]]:
    """Replace the body of every sensitive file's diff with a placeholder.

    Returns ``(clean_diff, withheld_paths)``. The ``diff --git`` header is kept (it only holds
    paths), so the target agent can see *that* the file changed.
    """
    withheld: list[str] = []
    out: list[str] = []
    for header, chunk in split_diff(diff):
        paths = diff_paths(header)
        if paths and any(is_sensitive_path(p) for p in paths):
            withheld.append(paths[-1])
            out.append(f"{header}\n{OMITTED}\n")
        else:
            out.append(chunk)
    return "".join(out), withheld
