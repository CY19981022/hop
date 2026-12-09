"""Pack builder. OWNER: module E.

Pipeline:  Session --facts--> SessionFacts  \
           repo   --git----> GitState        +--> HandoffPack --redact--> render (md / json)
           Session --tests-> TestRun         /
"""

from hop.pack.budget import estimate_tokens
from hop.pack.builder import build_pack, write_pack
from hop.pack.git import collect_git_state
from hop.pack.redact import Redactor, redact_pack, redact_text
from hop.pack.render import render_markdown
from hop.pack.sensitive import is_sensitive_path
from hop.pack.tests_detect import detect_test_command, rerun_tests

__all__ = [
    "Redactor",
    "build_pack",
    "collect_git_state",
    "detect_test_command",
    "estimate_tokens",
    "is_sensitive_path",
    "redact_pack",
    "redact_text",
    "render_markdown",
    "rerun_tests",
    "write_pack",
]
