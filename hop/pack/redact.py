"""Secret redaction. OWNER: module E.

Layers, applied in this order to every free-text field of a pack:

1. provider-specific token shapes (AWS, GitHub, OpenAI, Anthropic, Slack, Stripe, Google, ...);
2. private-key blocks (also unterminated ones, e.g. a diff cut in the middle of a key);
3. bearer tokens, credentials inside URLs, ``NAME=value`` assignments whose name looks secret,
   secret-looking CLI flags (``--password x``), e-mail addresses;
4. **entropy detection**: long random-looking tokens (base64/hex/base62) that no rule above knows.

Deliberately conservative on false negatives: when in doubt, redact. Every redaction leaves a
``[REDACTED:<kind>]`` marker so the target agent knows something was cut. Best effort, not a
guarantee (the CLI says so). Files that must never enter a pack at all are handled one level up
(:mod:`hop.pack.sensitive`).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from hop.model import HandoffPack, RedactionReport

# (kind, pattern, group-to-replace or 0)
_PEM_END = r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----"
# Quoted value shared by the assignment and CLI-flag rules: opening quote (" ' ` or triple),
# body allowing spaces and escaped quotes, optional closing quote (unterminated => end of line).
_QUOTED_VALUE = r"""(?P<q>"{3}|'{3}|["'`])(?P<val>(?:\\.|(?!(?P=q))[^\\\n])*)(?P=q)?"""

# The same value written inside another string, i.e. with backslash-escaped quotes: \"secret\"
# (JSON logs, Python/shell string literals). ``esc`` is the run of backslashes; the closing quote
# must repeat it exactly, so ``\\\"`` (double escaping) works too.
_ESC_QUOTED_VALUE = (
    r"""(?P<esc>\\+)(?P<q>["'])(?P<val>(?:(?!(?P=esc)(?P=q)).)*)(?:(?P=esc)(?P=q))?"""
)
_ASSIGN_NAME = (
    r"\b(?P<name>(?:[A-Z0-9_.\-]*(?:SECRET|TOKEN|PASSWORD|PASSWD|API[_-]?KEY|ACCESS[_-]?KEY"
    r"|PRIVATE[_-]?KEY|CREDENTIAL)[A-Z0-9_.\-]*|(?:[A-Z0-9_.\-]+[_\-.])?KEY|(?:[A-Z0-9_.\-]+[_\-.])?PWD))"
)
_FLAG_NAME = (
    r"(?i)(?<![\w-])--?(?:password|passwd|pwd|token|secret|api[_-]?key|auth[_-]?token)(?:=|\s+)"
)

_RULES: list[tuple[str, re.Pattern[str], int]] = [
    (
        "private-key",
        re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----.*?" + _PEM_END, re.S),
        0,
    ),
    (  # header + base64 body whose END line is missing (truncated diff, cut-off tool output)
        "private-key",
        re.compile(
            r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----(?:[\s\\]*[A-Za-z0-9+/=:,.\-]{8,})*"
        ),
        0,
    ),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0),
    (
        "github-token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b"),
        0,
    ),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"), 0),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"), 0),
    ("openai-key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{32,}"), 0),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), 0),
    ("google-oauth-token", re.compile(r"\bya29\.[A-Za-z0-9_\-]{20,}"), 0),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"), 0),
    ("sendgrid-key", re.compile(r"\bSG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}"), 0),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), 0),
    (
        # incoming-webhook URL: only the last path segment is secret; T.../B... identify the workspace
        "slack-webhook",
        re.compile(
            r"(?i)\bhttps?://hooks\.slack\.com/(?:services|workflows|triggers)/"
            r"[A-Za-z0-9]+/[A-Za-z0-9]+/(?:[A-Za-z0-9]+/)?([A-Za-z0-9_\-]{8,})"
        ),
        1,
    ),
    ("stripe-key", re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}"), 0),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}\b"), 0),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b"),
        0,
    ),
    # >= 20 chars as before; shorter (8+) only when letters and digits are mixed, so prose such
    # as "Bearer authentication" is left alone
    ("bearer-token", re.compile(r"(?i)\bbearer[ \t]+([A-Za-z0-9._~+/\-]{8,}=*)"), 1),
    # userinfo may have an empty user name: redis://:password@host
    ("url-credentials", re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s/:@]*:([^\s/@]+)@"), 1),
    ("azure-storage-key", re.compile(r"(?i)\bAccountKey=([A-Za-z0-9+/]{20,}={0,2})"), 1),
    (
        # quoted flag value: --password "a b c" / --password='my pass phrase'
        "secret-flag-quoted",
        re.compile(_FLAG_NAME + _QUOTED_VALUE),
        0,
    ),
    (
        # the same inside a string: cmd = "deploy --password \\"hunter2secret\\""
        "secret-flag-quoted",
        re.compile(_FLAG_NAME + _ESC_QUOTED_VALUE),
        0,
    ),
    (
        "secret-flag",
        re.compile(_FLAG_NAME + r"""(?![-\"'`]|\\+[\"'])([^\s\"']{4,})"""),
        1,
    ),
    (
        # quoted value: the *whole* quoted string (may contain spaces and escaped quotes)
        "secret-assignment",
        re.compile(r"(?ix)" + _ASSIGN_NAME + r"""["']?\s*[:=]\s*""" + _QUOTED_VALUE),
        0,
    ),
    (
        # quoted value written inside another string: {\"password\": \"hunter2secret\"}
        "secret-assignment",
        re.compile(r"(?ix)" + _ASSIGN_NAME + r"""(?:\\+["'])?\s*[:=]\s*""" + _ESC_QUOTED_VALUE),
        0,
    ),
    (
        "secret-assignment-bare",
        re.compile(
            r"(?ix)"
            + _ASSIGN_NAME
            + r"""["']?\s*[:=]\s*(?P<q>["']?)(?!\\+["'])(?P<val>[^\s"'`,;]{6,})"""
        ),
        0,  # special-cased in Redactor.redact (needs to see the quote and the rest of the line)
    ),
    (
        "email",
        re.compile(
            r"(?<![\w.%+\-/])([A-Za-z0-9._%+\-]+)@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,})\b"
        ),
        0,
    ),
]

# --- helpers deciding that a match is a *reference* to a secret, not the secret ----------------
_REFERENCE = re.compile(
    r"""(?ix)^(?:
        \$\{?[A-Z_][A-Z0-9_]*\}?        # $VAR / ${VAR}
        | %[A-Z_][A-Z0-9_]*%            # %VAR%
        | \{\{.*                         # {{ template }}
        | <[^>]*>?                       # <your-token>
        | (?:os\.)?(?:environ|getenv)\b.*
        | process\.env.*
        | (?:str|int|bool|float|bytes|none|null|nil|true|false|any|optional|string|number|boolean|
             list|dict|secret|password|token|changeme|example|placeholder|xxx+|\*{3,}|\.{3,})\b.*
        | self\.\w+$
        | \w+\(\)?$                      # call / bare identifier such as get_token()
    )$""",
)


def _is_reference(value: str) -> bool:
    v = value.strip("\"'`")
    return bool(_REFERENCE.match(v)) or v.startswith("[REDACTED")


_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DOTTED = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")
_NUMBER = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
_TOKEN_CHARSET = re.compile(
    r"^[A-Za-z0-9+/=_.\-]+$"
)  # one whitespace-free token, base64 alphabet incl.
_BRACKETS = set("()[]{}")
MIN_TOKEN_SECRET_LEN = 16
MAX_IDENTIFIER_LEN = 24  # longer snake/camel words are unusual as variable names
# an operator that is *separated by whitespace* from what follows: `tokens + 1`, `x - y`, `pw or d`
# word operators only count when a code-looking operand follows (identifier/number/( ), not prose
_OPERAND = r"(?=\s*(?:[A-Za-z_]\w*(?:[.(\[]|$|\s*$)|\d|\())"
_SPACED_OPERATOR = re.compile(
    r"[ \t]+(?:(?:\*\*|//|<<|>>|[-+*/%<>=!&|^]=?|\.(?!\d))"
    + _OPERAND
    + r"|(?:and|or|not)\b"
    + _OPERAND
    + r")"
)
_CALL_OR_INDEX_NEXT = re.compile(r"^(?:\(|\[)")


def _mixed_alnum(value: str) -> bool:
    return any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


def _dotted_is_secret(value: str) -> bool:
    """A dotted value is a secret when the whole thing or one segment looks like key material."""
    if looks_like_secret_token(value):
        return True
    return any(looks_like_secret_token(seg) for seg in value.split("."))


def _is_code_value(value: str, rest: str) -> bool:
    """Is an *unquoted* assignment value code (identifier, call, attribute, spaced expression)?

    ``rest`` is the text following the value on the same line. Tight ``/``, ``+``, ``=`` inside a
    token (base64!) are NOT operators; only whitespace-separated operators, brackets, calls and
    subscripts make an expression.
    """
    if _is_reference(value):
        return True
    if any(c in _BRACKETS for c in value):
        return True  # call / subscript / literal container
    if _CALL_OR_INDEX_NEXT.match(rest):
        return True  # `get_token()`, `tokens[0]` (the bracket was cut off by the value class)
    if _SPACED_OPERATOR.match(rest):
        return True  # `tokens + 1`, `token - 1`
    if _NUMBER.match(value):
        return True
    # one whitespace-free token that is long or mixes letters and digits: a literal secret,
    # even when it contains base64 characters (+ / =) or dots
    if (
        _TOKEN_CHARSET.match(value)
        and (len(value) >= MIN_TOKEN_SECRET_LEN or _mixed_alnum(value))
        and not (_DOTTED.match(value) and not _dotted_is_secret(value))
    ):
        return False
    if _DOTTED.match(value):
        return not _dotted_is_secret(value)  # config.secret / os.environ / self.x
    if _IDENT.match(value) and len(value) <= MAX_IDENTIFIER_LEN:
        has_digit = any(c.isdigit() for c in value)
        has_alpha = any(c.isalpha() for c in value)
        if not (has_digit and has_alpha):
            return True  # bare identifier (`password`, `TOKEN_VALUE`) - a reference, not a literal
        if "_" in value and value.islower():
            return True  # snake_case variable such as `api_key_2`
    return False


_QUOTED_PLACEHOLDER = re.compile(
    r"""(?x)^\s*(?:
        \$\{[^}]*\}          # ${VAR} / ${DB PASS}
        | \$[A-Za-z_]\w*     # $VAR
        | <[^>]*>             # <your password>
        | \{\{[^}]*\}\}       # {{ template }}
        | %[^%]+%             # %VAR%
    )\s*$"""
)
MIN_QUOTED_LEN = 6  # same minimum as the unquoted rule ...
MIN_QUOTED_PUNCT_LEN = (
    5  # ... but a short value with -/_/. between letters (``x-y-z``) is still a literal
)
MIN_QUOTED_SPACED_LEN = 3  # ... but a quoted value with whitespace is a pass phrase, redact from 3


_INNER_PUNCT = re.compile(r"[A-Za-z0-9][-_.][A-Za-z0-9]")


def _is_quoted_placeholder(val: str) -> bool:
    return bool(_QUOTED_PLACEHOLDER.match(val)) or val.startswith("[REDACTED")


def _quoted_worth_redacting(val: str) -> bool:
    stripped = val.strip()
    if len(stripped) >= MIN_QUOTED_LEN:
        return True
    if len(stripped) >= MIN_QUOTED_PUNCT_LEN and _INNER_PUNCT.search(stripped):
        return True
    # short but contains whitespace => pass phrase such as "a b"; single short words ("abc") stay
    return len(stripped) >= MIN_QUOTED_SPACED_LEN and any(c.isspace() for c in stripped)


# --- quoted constants that merely *name* a secret (not hold one) ---------------------------------
# Only the *variable name* can trigger a pass-through: it must end in a non-secret suffix saying it
# holds a name / path / URL / ... (SECRET_NAME, TOKEN_FILE, apiKeyHeader). The shape of the value
# (header-like, snake_case, path-like) is never a reason on its own: password = "Summer-Time" or
# password = "/my/pass" are secrets.
_META_SUFFIXES = "name|header|file|path|dir|url|uri|endpoint|env|var|field|param|label"
# the *last* segment of the name says what the credential is: api_key, my_token, db_password ...
_CREDENTIAL_SEGMENTS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "pass",
        "secret",
        "token",
        "key",
        "credential",
        "credentials",
        "auth",
    }
)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NAME_SEP = re.compile(r"[_.\-]+")
MIN_RANDOM_MIXED_LEN = 8


def _name_segments(name: str) -> list[str]:
    parts = _NAME_SEP.split(_CAMEL_BOUNDARY.sub("_", name))
    return [x.lower() for x in parts if x]


def _has_meta_suffix(name: str | None) -> bool:
    """True when the variable name ends in a non-secret suffix and is not itself a credential."""
    if not name:
        return False
    segs = _name_segments(name)
    if len(segs) < 2:
        return False
    last = segs[-1]
    return last in _META_SUFFIXES.split("|") and last not in _CREDENTIAL_SEGMENTS


def _random_candidate(word: str) -> str:
    """Strip a URL down to its path so that ``https://host/...`` is judged by its path only."""
    m = re.match(r"(?i)^[a-z][a-z0-9+.\-]*://[^/\s]*(.*)$", word)
    return m.group(1) if m else word


def _looks_random(word: str) -> bool:
    word = _random_candidate(word)
    if looks_like_secret_token(word):
        return True
    if any(looks_like_secret_token(seg) for seg in re.split(r"[/\\]", word)):
        return True
    core = word.strip("/")
    return (
        len(core) >= MIN_RANDOM_MIXED_LEN
        and _mixed_alnum(core)
        and "/" not in core
        and "." not in core
    )


def _quoted_is_constant(val: str, name: str | None) -> bool:
    """A quoted value that is the *name of* / *path to* a secret rather than the secret itself.

    Pass-through requires the variable name to end in a non-secret suffix (NAME/HEADER/FILE/PATH/
    URL/...), e.g. ``API_KEY_HEADER = "X-Api-Key"``, ``SECRET_NAME = "db_password"``,
    ``TOKEN_FILE = "/etc/tokens.txt"``. Values that look random / alphanumeric-mixed still count as
    secrets, and CLI flags (no variable name) never pass through.
    """
    return _has_meta_suffix(name) and not any(_looks_random(w) for w in val.split())


# prose in a commit subject: 2-4 purely alphabetic words, e.g. `--password "a b c"`
_PROSE_MAX_WORDS = 4
_PROSE_MAX_WORD_LEN = 12


MIN_BEARER_LEN = 20  # unchanged from the original rule
MIN_BEARER_MIXED_LEN = 8  # shorter bearer tokens only when letters and digits are mixed


def _bearer_worth_redacting(tok: str) -> bool:
    tok = tok.rstrip("=")
    if len(tok) >= MIN_BEARER_LEN:
        return True
    return len(tok) >= MIN_BEARER_MIXED_LEN and _mixed_alnum(tok)


def _is_prose_words(val: str) -> bool:
    words = val.split()
    return 2 <= len(words) <= _PROSE_MAX_WORDS and all(
        w.isalpha() and len(w) <= _PROSE_MAX_WORD_LEN for w in words
    )


# --- entropy detection ---------------------------------------------------------------------------
_CANDIDATE = re.compile(r"(?<![A-Za-z0-9_\-+/=.])[A-Za-z0-9_\-+/=]{24,}(?![A-Za-z0-9_\-+/=])")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_HEX = re.compile(r"^[0-9a-fA-F]+$")
_INTEGRITY = re.compile(r"^(?:sha(?:1|256|384|512)|md5)[-=]")
_WORDLIKE = re.compile(r"[A-Z]?[a-z]{3,}|[A-Z]{2,}(?![a-z])")
MAX_WORDLIKE_RATIO = 0.6  # CamelCase identifiers are mostly made of dictionary-ish runs
MIN_ENTROPY_MIXED = 4.0  # bits/char, base62/base64 style
MIN_ENTROPY_HEX = 3.3  # bits/char, hex strings (max possible is 4.0)


def shannon_entropy(s: str) -> float:
    """Shannon entropy in bits per character."""
    if not s:
        return 0.0
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in Counter(s).values())


def looks_like_secret_token(tok: str) -> bool:
    """Heuristic: does ``tok`` look like random key material rather than an identifier or path?"""
    tok = tok.strip("=")
    if len(tok) < 24 or _UUID.match(tok) or _INTEGRITY.match(tok):
        return False
    has_digit = any(c.isdigit() for c in tok)
    if not has_digit:
        return False  # words, snake_case names, paths: practically never random keys
    if _HEX.match(tok):
        if len(tok) in (40, 64):  # git object ids / sha256 digests are everywhere in repos
            return False
        return shannon_entropy(tok) >= MIN_ENTROPY_HEX
    has_upper = any(c.isupper() for c in tok)
    has_lower = any(c.islower() for c in tok)
    if "/" in tok:  # a path unless it is base64-ish with mixed case
        segs = [x for x in tok.split("/") if x]
        if len(segs) > 1 and all(x.islower() or x.isdigit() or "_" in x for x in segs):
            return False
    if not (has_upper and has_lower):
        return False
    words = sum(len(w) for w in _WORDLIKE.findall(tok))
    if words / len(tok) > MAX_WORDLIKE_RATIO:
        return False
    return shannon_entropy(tok) >= MIN_ENTROPY_MIXED


@dataclass
class Redactor:
    """Reusable redactor accumulating a :class:`RedactionReport` across many strings."""

    report: RedactionReport

    def __init__(self, *, entropy: bool = True) -> None:
        self.report = RedactionReport()
        self.entropy = entropy
        self.prose_mode = False  # see redact_subject

    def _hit(self, kind: str) -> str:
        self.report.count += 1
        self.report.kinds[kind] = self.report.kinds.get(kind, 0) + 1
        return f"[REDACTED:{kind}]"

    def _assignment_sub(self, m: re.Match[str], kind: str = "secret-assignment") -> str:
        """Shared by the assignment rules and the quoted CLI-flag rule (``kind`` = marker name)."""
        val = m.group("val")
        if val.startswith("[REDACTED"):
            return m.group(0)
        quoted = bool(m.group("q"))
        if quoted:
            # a quoted *reference* such as "${DB_PASSWORD}" or "<your password>" is not a literal
            if _is_quoted_placeholder(val):
                return m.group(0)
            if not _quoted_worth_redacting(val):
                return m.group(0)
            if _quoted_is_constant(val, m.groupdict().get("name")):
                return m.group(0)
            if self.prose_mode and _is_prose_words(val):
                return m.group(0)
        else:
            line_end = m.string.find("\n", m.end())
            rest = m.string[m.end() : line_end if line_end != -1 else len(m.string)]
            if _is_code_value(val, rest):
                return m.group(0)
        s, e = m.span("val")
        marker = self._hit(kind)
        return m.group(0)[: s - m.start()] + marker + m.group(0)[e - m.start() :]

    def redact(self, text: str) -> str:
        if not text:
            return text
        for kind, pat, grp in _RULES:

            def sub(m: re.Match[str], kind: str = kind, grp: int = grp) -> str:
                if kind == "secret-assignment":
                    return self._assignment_sub(m)
                if kind == "secret-assignment-bare":
                    # a quote in front means the quoted rules above already judged this value
                    return m.group(0) if m.group("q") else self._assignment_sub(m)
                if kind == "secret-flag-quoted":
                    return self._assignment_sub(m, "secret-flag")
                if grp and (m.group(grp) is None or _is_reference(m.group(grp))):
                    return m.group(0)
                if kind == "bearer-token" and not _bearer_worth_redacting(m.group(grp)):
                    return m.group(0)
                if kind == "email" and (
                    m.group(1).lower() in {"git", "noreply", "no-reply"}
                    or m.group(2).lower() in {"example.com", "example.org", "example.invalid"}
                ):
                    return m.group(0)
                if grp == 0:
                    return self._hit(kind)
                marker = self._hit(kind)
                s, e = m.span(grp)
                return m.group(0)[: s - m.start()] + marker + m.group(0)[e - m.start() :]

            text = pat.sub(sub, text)
        if self.entropy:
            text = _CANDIDATE.sub(self._entropy_sub, text)
        return text

    def redact_subject(self, text: str) -> str:
        """Redact a one-line commit subject.

        Same as :meth:`redact`, except that a quoted value made of 2-4 short purely-alphabetic words
        (``--password "a b c"`` quoted as an example in a commit title) is left alone. Everything
        else - provider tokens, entropy, unquoted values, quoted values with digits/symbols - is
        still redacted. Commands, messages, diffs and test output never use this mode.
        """
        self.prose_mode = True
        try:
            return self.redact(text)
        finally:
            self.prose_mode = False

    def _entropy_sub(self, m: re.Match[str]) -> str:
        return self._hit("high-entropy") if looks_like_secret_token(m.group(0)) else m.group(0)


def redact_text(text: str, *, entropy: bool = True) -> tuple[str, RedactionReport]:
    r = Redactor(entropy=entropy)
    out = r.redact(text)
    return out, r.report


def redact_pack(pack: HandoffPack, redactor: Redactor | None = None) -> HandoffPack:
    """Redact every free-text field of the pack in place and fill ``pack.redactions``.

    Idempotent; passing the same ``redactor`` that already processed parts of the pack keeps the
    report cumulative.
    """
    r = redactor or Redactor()
    f = pack.facts
    f.goal = r.redact(f.goal)
    for d in f.decisions:
        d.text = r.redact(d.text)
        d.rationale = r.redact(d.rationale) if d.rationale else d.rationale
    for a in f.failed_attempts:
        a.text = r.redact(a.text)
        a.reason = r.redact(a.reason) if a.reason else a.reason
    f.next_steps = [r.redact(s) for s in f.next_steps]
    f.open_questions = [r.redact(s) for s in f.open_questions]
    pack.git.diff = r.redact(pack.git.diff)
    pack.git.diff_stat = r.redact(pack.git.diff_stat)
    pack.git.error = r.redact(pack.git.error) if pack.git.error else pack.git.error
    for c in pack.git.recent_commits:
        c.subject = r.redact_subject(c.subject)
        c.author = r.redact(c.author) if c.author else c.author
    for sh in pack.git.stashes:
        sh.message = r.redact(sh.message)
        sh.stat = r.redact(sh.stat) if sh.stat else sh.stat
    if pack.last_test_run:
        t = pack.last_test_run
        t.command, t.summary, t.output_tail = (
            r.redact(t.command),
            r.redact(t.summary),
            r.redact(t.output_tail),
        )
    for m in pack.recent_messages:
        m.text = r.redact(m.text)
    for u in pack.user_messages:
        u.text = r.redact(u.text)
    if pack.latest_instruction is not None:
        pack.latest_instruction.text = r.redact(pack.latest_instruction.text)
    if pack.limit_event:
        pack.limit_event.message = r.redact(pack.limit_event.message)
    pack.warnings = [r.redact(w) for w in pack.warnings]
    pack.redactions = r.report
    return pack
