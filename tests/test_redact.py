import pytest
from test_pack_support import random_key

from hop.model import GitCommit, HandoffPack, Message, TestRun
from hop.pack.redact import Redactor, redact_pack, redact_text

# Synthetic secrets built at runtime so this file never contains a scannable token literal.
GH = "ghp_" + "A1b2C3d4" * 5
SK = "sk-" + "Zy9x8W7v" * 5
ANT = "sk-ant-api03-" + "Qq1Ww2Ee3Rr4" * 3
SLACK = "xoxb-" + "1234567890-" + "abcdefghij"
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n-----END RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("key AKIAIOSFODNN7EXAMPLE here", "aws-access-key"),
        (f"token {GH} end", "github-token"),
        (f"OPENAI {SK}", "openai-key"),
        (f"export X={ANT}", "anthropic-key"),
        (f"slack {SLACK}", "slack-token"),
        (f"-----\n{PEM}\n", "private-key"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789", "bearer-token"),
        ("git clone https://user:s3cretpass@example.invalid/r.git", "url-credentials"),
        ("DATABASE_PASSWORD=hunter2hunter2", "secret-assignment"),
        ("api_key: 'abcd1234efgh'", "secret-assignment"),
    ],
)
def test_detects(text, kind):
    out, rep = redact_text(text)
    assert f"[REDACTED:{kind}]" in out
    assert rep.kinds.get(kind, 0) >= 1 and rep.count >= 1


def test_leaves_ordinary_text_alone():
    text = "def parse_token(s): return s.split(',')  # tokens are not secrets\nHOME=/home/dev"
    out, rep = redact_text(text)
    assert out == text and rep.count == 0


def test_keeps_variable_name_and_marks_value():
    out, _ = redact_text("DATABASE_PASSWORD=hunter2hunter2")
    assert out == "DATABASE_PASSWORD=[REDACTED:secret-assignment]"


def test_idempotent():
    once, _ = redact_text("API_TOKEN=abcdef123456")
    twice, rep = redact_text(once)
    assert once == twice and rep.count == 0


def test_redact_pack_covers_all_free_text():
    p = HandoffPack()
    p.facts.goal = f"use {GH}"
    p.git.diff = "+PASSWORD=hunter2hunter2"
    p.warnings = ["AKIAIOSFODNN7EXAMPLE"]
    redact_pack(p)
    blob = str(p.to_dict())
    assert GH not in blob and "hunter2hunter2" not in blob and "AKIAIOSFODNN7EXAMPLE" not in blob
    assert p.redactions.count == 3


# ---- additional providers / shapes --------------------------------------------------------------

GL = "glpat-" + "aB3dE5gH7jK9mN1pQ3sT"
HF = "hf_" + "AbCdEfGh12" * 4
SG = "SG." + "abcdefgh12345678" + "." + "ijklmnop87654321"
PEM_NO_END = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmU\nAAAAB3NzaC1yc2EAAAADAQABAAABgQ"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (f"x {GL}", "gitlab-token"),
        (f"x {HF}", "huggingface-token"),
        (f"x {SG}", "sendgrid-key"),
        ("AccountKey=" + "QWNjb3VudEtleVZhbHVl" * 3 + "==", "azure-storage-key"),
        ("mysql --password hunter22 -h db", "secret-flag"),
        ("tool --api-key=abcd1234 run", "secret-flag"),
        ('{"password": "hunter2hunter2"}', "secret-assignment"),
        ("contact alice.smith@corp-mail.io please", "email"),
        ("ya29." + "a0AfH6SMB" * 3, "google-oauth-token"),
    ],
)
def test_more_detectors(text, kind):
    out, rep = redact_text(text)
    assert f"[REDACTED:{kind}]" in out and rep.kinds.get(kind, 0) >= 1


def test_unterminated_private_key_is_redacted_but_following_prose_survives():
    out, rep = redact_text(PEM_NO_END + "\nthis is ordinary prose after the cut")
    assert "b3BlbnNzaC1rZXk" not in out and rep.kinds["private-key"] == 1
    assert "ordinary prose after the cut" in out


def test_key_cut_in_the_middle_by_truncation_is_still_caught():
    # the START of a key block survives a truncation that removes END; the body must still go
    out, _ = redact_text(
        "+-----BEGIN RSA PRIVATE KEY-----\n+MIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX6Ppy1tP"
    )
    assert "MIIBOgIBAAJ" not in out


@pytest.mark.parametrize(
    "text",
    [
        "token = os.environ['SERVICE_TOKEN']",
        "api_key: Optional[str] = None",
        "PASSWORD=$DB_PASSWORD",
        "password: ${DB_PASSWORD}",
        "secret = get_secret()",
        "TOKEN=<your-token-here>",
        "contact git@github.com:org/repo.git",
        "reach me at dev@example.com",
    ],
)
def test_references_and_placeholders_are_not_redacted(text):
    out, rep = redact_text(text)
    assert out == text and rep.count == 0


# ---- entropy detection ----------------------------------------------------------------------------


def test_entropy_catches_unknown_provider_key():
    key = random_key(40)
    out, rep = redact_text(f"service gave us {key} yesterday")
    assert key not in out and rep.kinds == {"high-entropy": 1}


def test_entropy_catches_many_random_keys():
    hits = sum(
        redact_text(f"k={random_key(n, seed)}")[1].count > 0
        for seed in range(30)
        for n in (32, 40, 48)
    )
    assert hits >= 85  # of 90 (long random strings are near-certain to be flagged)


def test_entropy_can_be_switched_off():
    key = random_key(40)
    assert redact_text(f"x {key}", entropy=False)[0] == f"x {key}"


@pytest.mark.parametrize(
    "text",
    [
        "commit 7f1c2d3e4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c9d fixes it",  # git sha-1
        "sha256 " + "ab12" * 16,  # hex sha-256
        "id 123e4567-e89b-12d3-a456-426614174000",  # uuid
        "see src/hop/adapters/claude_helpers_v2/parser_utils.py",
        "class TestParserHandlesUnicodeInput2(Base): pass",
        "def test_parse_due_date_with_timezone_offset_2026():",
        "integrity sha512-" + "AbCdEf0123456789" * 6,
        "AbstractSingletonProxyFactoryBean1234",
        "https://example.com/some/long/path/segment/without/secrets",
        "x" * 60,
    ],
)
def test_entropy_does_not_flag_ordinary_tokens(text):
    out, rep = redact_text(text)
    assert out == text and rep.count == 0


def test_pack_redaction_report_is_cumulative_and_idempotent():
    p = HandoffPack()
    p.facts.next_steps = [f"rotate {GH}"]
    p.last_test_run = None
    r = Redactor()
    redact_pack(p, r)
    redact_pack(p, r)
    assert r.report.count == 1 and p.redactions.kinds == {"github-token": 1}


# ---- secret-assignment must not eat ordinary code (regression: rate-limiter `self.tokens = min(...)`) --

GH_ASSIGN = "ghp_" + "A1b2C3d4" * 5


@pytest.mark.parametrize(
    "text",
    [
        "        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)",
        "+        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)",
        "tokens = get_tokens()",
        "token = get_token()",
        'password = os.environ["X"]',
        'secret = os.environ["X"]',
        "self.password = password",
        "tokens = tokens + 1",
        "token = token - 1",
        "token = tokens[0]",
        "token = cfg.token",
        "password = self._password",
        "private_key = load_key(path)",
        "token = secrets.token_hex(16)",
        "password = pw or default",
        "secret = a if b else c",
        "token = TOKEN_VALUE",
        "api_key = None",
        "token = 123456",
    ],
)
def test_code_like_assignment_is_not_redacted(text):
    out, rep = redact_text(text)
    assert out == text and rep.count == 0


@pytest.mark.parametrize(
    "text",
    [
        f'token = "{GH_ASSIGN}"',
        'password = "hunter2hunter2"',
        "api_key: 'abcd1234efgh'",
        '{"password": "hunter2hunter2"}',
        "SECRET_KEY=abcd1234efgh",
        "API_TOKEN=sk-abc123def456",
        "export API_TOKEN=abc123def456ghi",
        "DATABASE_PASSWORD=hunter2hunter2",
        "password: hunter2",
        "secret: hunter2 # comment",
        "DB_PASSWORD=p@ssw0rd!",
        "DB_PASSWORD=Sup3rS3cret!",
        "token=abc123",
        "password = changeme123",
        "SECRET_KEY=django-insecure-abc",
    ],
)
def test_literal_secret_assignment_is_still_redacted(text):
    out, rep = redact_text(text)
    assert "[REDACTED:" in out and rep.count >= 1
    for leak in ("hunter2hunter2", "abcd1234efgh", "abc123def456", GH_ASSIGN, "p@ssw0rd"):
        assert leak not in out


# ---- base64-style unquoted secrets must not be mistaken for expressions (regression of dac0b9d) ----

AWS_B64 = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYKEY12"  # shape of the AWS documentation example secret


@pytest.mark.parametrize(
    "text",
    [
        f"AWS_SECRET_ACCESS_KEY={AWS_B64}",
        "SECRET=abc+def/ghi123==",
        "KEY=abc/def+ghi==",
        "TOKEN=Zm9vYmFyYmF6cXV4MTIz",
        "secret = x.Zm9vYmFyYmF6cXV4MTIzNDU2",
        "API_KEY=abc/def+ghi==",
    ],
)
def test_base64_like_unquoted_assignment_is_redacted(text):
    out, rep = redact_text(text)
    assert "[REDACTED:" in out and rep.count >= 1
    for leak in (AWS_B64, "abc+def/ghi123", "abc/def+ghi", "Zm9vYmFyYmF6cXV4MTIz"):
        assert leak not in out


@pytest.mark.parametrize(
    "text",
    [
        "token = config.secret",
        "token = os.environ",
        "token = self.x",
        "token = token - 1",
        "DATABASE_PASSWORD=hunter2hunter2 and then some prose follows",
    ],
)
def test_dotted_references_and_spaced_operators_vs_prose(text):
    out, _ = redact_text(text)
    if text.startswith("DATABASE_PASSWORD"):
        assert "hunter2hunter2" not in out  # 'and' is prose here, not a code operator
    else:
        assert out == text


# ---- quoted values containing spaces must be redacted as a whole ---------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('password = "correct horse"', 'password = "[REDACTED:secret-assignment]"'),
        ("secret: 'my long pass phrase'", "secret: '[REDACTED:secret-assignment]'"),
        (
            '"password": "correct horse battery"',
            '"password": "[REDACTED:secret-assignment]"',
        ),
        ('PASSWORD="my pass phrase"', 'PASSWORD="[REDACTED:secret-assignment]"'),
        ('token: "two words here"', 'token: "[REDACTED:secret-assignment]"'),
        ("password = `backtick value here`", "password = `[REDACTED:secret-assignment]`"),
        ('secret = """triple quoted text"""', 'secret = """[REDACTED:secret-assignment]"""'),
        # escaped quote inside the value does not end it
        ('password = "a \\" b"', 'password = "[REDACTED:secret-assignment]"'),
        # no closing quote: redact to the end of the line, never into the next line
        (
            'password = "unterminated value\nnext line stays"',
            'password = "[REDACTED:secret-assignment]\nnext line stays"',
        ),
        # several assignments on one line: only the secret one is touched
        (
            'password = "a b c", user = "bob"',
            'password = "[REDACTED:secret-assignment]", user = "bob"',
        ),
        (
            "PASSWORD='my pass phrase' ; export USER=bob",
            "PASSWORD='[REDACTED:secret-assignment]' ; export USER=bob",
        ),
        # short pass phrase containing whitespace (>= 3 chars) is redacted ...
        ('password = "a b"', 'password = "[REDACTED:secret-assignment]"'),
    ],
)
def test_quoted_value_with_spaces_is_redacted_whole(text, expected):
    assert redact_text(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        'password = "${DB PASS}"',
        'password = "${DB_PASSWORD}"',
        'password = "<your password>"',
        "token: '$TOKEN'",
        'password = ""',
        'token = "abc"',  # short single word, unchanged (same minimum length as before)
        'password = "x"',
    ],
)
def test_quoted_placeholders_and_tiny_values_are_kept(text):
    assert redact_text(text)[0] == text


# ---- quoted values of CLI flags (--password "a b c") ---------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('--password "a b c"', '--password "[REDACTED:secret-flag]"'),
        ("--password 'my pass phrase'", "--password '[REDACTED:secret-flag]'"),
        ('--password="correct horse"', '--password="[REDACTED:secret-flag]"'),
        ('--token "x \\" y z"', '--token "[REDACTED:secret-flag]"'),
        ('-password "a b c"', '-password "[REDACTED:secret-flag]"'),
        ('--api-key "two words"', '--api-key "[REDACTED:secret-flag]"'),
        # following arguments are not swallowed
        ('--password "a b c" --user bob', '--password "[REDACTED:secret-flag]" --user bob'),
        # short pass phrase with whitespace is redacted (same threshold as quoted assignment)
        ('--password "a b"', '--password "[REDACTED:secret-flag]"'),
    ],
)
def test_quoted_flag_value_is_redacted_whole(text, expected):
    assert redact_text(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        '--password "${DB PASS}"',
        '--password "<your password>"',
        '--password "$DB_PASSWORD"',
        '--password ""',
        '--password "abc"',  # short single word: unchanged, same minimum as quoted assignment
        # unquoted flags behave as before
        "mysql --password hunter22 -h db",
        "--token=abcd1234",
        "--token abc123",
    ],
)
def test_quoted_flag_placeholders_and_unquoted_flags(text):
    out = redact_text(text)[0]
    if text in ("mysql --password hunter22 -h db", "--token=abcd1234", "--token abc123"):
        assert "[REDACTED:secret-flag]" in out
    else:
        assert out == text


# ---- escaped quotes: values written inside another string (JSON logs, code literals) -------------

ESC_Q = "\\" + '"'  # backslash + double quote, as it appears in JSON logs / string literals


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # the reported case: a flag inside a double-quoted string
        (
            'cmd = "deploy --password \\"hunter2secret\\""',
            'cmd = "deploy --password \\"[REDACTED:secret-flag]\\""',
        ),
        # JSON log line
        (
            '{"log": "run --token \\"abc def ghi\\" now"}',
            '{"log": "run --token \\"[REDACTED:secret-flag]\\" now"}',
        ),
        # assignment whose name and value are both escaped: JSON embedded in a JSON string
        (
            '{\\"password\\": \\"correct horse\\", \\"user\\": \\"bob\\"}',
            '{\\"password\\": \\"[REDACTED:secret-assignment]\\", \\"user\\": \\"bob\\"}',
        ),
        # name is plain, only the value is escaped
        (
            'API_KEY = \\"hunter2hunter2\\"',
            'API_KEY = \\"[REDACTED:secret-assignment]\\"',
        ),
        # double escaping (JSON in JSON in JSON): closing quote must repeat the escape
        (
            'x = "--password \\\\\\"hunter2secret\\\\\\" go"',
            'x = "--password \\\\\\"[REDACTED:secret-flag]\\\\\\" go"',
        ),
        # single quotes escaped as well
        (
            "run --password \\'hunter2secret\\' now",
            "run --password \\'[REDACTED:secret-flag]\\' now",
        ),
    ],
)
def test_escaped_quote_values_are_redacted(text, expected):
    out, rep = redact_text(text)
    assert out == expected
    assert "hunter2secret" not in out and rep.count >= 1


def test_the_reported_escaped_quote_case_literally():
    text = 'cmd = "deploy --password ' + ESC_Q + "hunter2secret" + ESC_Q + '"'
    assert "hunter2secret" not in Redactor().redact(text)


@pytest.mark.parametrize(
    "text",
    [
        # escaped placeholders / references stay readable
        'x = "--password \\"${DB_PASSWORD}\\" go"',
        'x = "--password \\"<your password>\\" go"',
        # not a secret name / flag: nothing to do
        'cmd = "deploy --user \\"bob smith\\""',
        '{"msg": "say \\"hello world\\""}',
        # escaped constant names are still constants
        '{\\"api_key_header\\": \\"X-Api-Key\\"}',
        # ordinary escaped quote inside a normal quoted value is unaffected by the new rules
        'note = "He said \\"hi\\" to me"',
    ],
)
def test_escaped_quotes_without_secrets_are_untouched(text):
    assert redact_text(text)[0] == text


def test_escaped_quote_flag_value_with_spaces_is_masked_whole():
    out = redact_text('x = "--password ' + ESC_Q + "a b c" + ESC_Q + '" y"')[0]
    assert out == 'x = "--password ' + ESC_Q + "[REDACTED:secret-flag]" + ESC_Q + '" y"'


# ---- quoted constants that name a secret (header / path / identifier) are not secrets -------------


@pytest.mark.parametrize(
    "text",
    [
        'API_KEY_HEADER = "X-Api-Key"',
        'SECRET_NAME = "db_password"',
        'TOKEN_FILE = "/etc/tokens.txt"',
        'AUTH_TOKEN_HEADER: "X-Auth-Token"',
        'password_field = "MY_PASSWORD_FIELD"',
        'PASSWORD_ENV = "DB_PASSWORD"',
        'token_path = "~/.config/hop/token.json"',
        'TOKEN_PATH = "./secrets/very/long/path/to/the/token.txt"',
        r'TOKEN_FILE = "C:\keys\token.txt"',
        'TOKEN_URL = "https://auth.example.com/oauth/token"',
        'secretName = "my db secret"',
        "api_key_header='x-api-key'",
        '{"api_key_header": "X-Api-Key"}',
    ],
)
def test_quoted_constants_naming_a_secret_are_kept(text):
    out, rep = redact_text(text)
    assert out == text and rep.count == 0


@pytest.mark.parametrize(
    "text",
    [
        'password = "swordfish"',  # plain word under a secret name: still a secret
        'password = "correct horse"',
        'password = "correct-horse"',  # lower-case kebab: pass-phrase shaped, not a header
        'password = "hunter2hunter2"',
        'SECRET_KEY = "abcd1234efgh"',
        'API_KEY = "X-Api-Key-9f8e7d6c"',  # digits => not a header name
        'TOKEN_PROFILE = "swordfish"',  # `profile` is not the suffix `file`
        'PROFILE_TOKEN = "hunter2hunter2"',
        'SECRET_NAME = "Zm9vYmFyYmF6cXV4MTIz"',  # metadata name but random-looking value
        'TOKEN_NAME = "abc123def456"',
        'TOKEN_FILE = "wJalrXUtnFEMI+K7MDENG=bPxRfiCYKEY12"',
        'password = "/Zm9vYmFy+cXV4YmFy=="',  # base64 that happens to start with a slash
        'password = "/etc/passwd1 and more words"',  # whitespace: not a bare path
        '--password "hunter2 x"',
        '--password "correct horse"',
        '--token "/Zm9vYmFy+cXV4=="',
    ],
)
def test_quoted_secrets_are_still_redacted_despite_constant_exemption(text):
    out, rep = redact_text(text)
    assert "[REDACTED:" in out and rep.count == 1


def test_unquoted_base64_secret_rule_is_untouched():
    for text in (
        "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYKEY12",
        "SECRET=abc+def/ghi123==",
        "KEY=abc/def+ghi==",
        "TOKEN=Zm9vYmFyYmF6cXV4MTIz",
    ):
        out, rep = redact_text(text)
        assert out.endswith("[REDACTED:secret-assignment]") and rep.count == 1, text


def test_quoted_rule_leaves_no_partial_redaction_in_the_interior():
    # quoted rule keeps the value => the unquoted rule must not mask a prefix of it afterwards
    text = 'TOKEN_FILE = "/etc/very/long/path/to/tokens.txt"'
    assert redact_text(text)[0] == text
    text = 'password = "${DB_PASSWORD_FROM_VAULT}"'
    assert redact_text(text)[0] == text


# ---- commit subjects: example text like --password "a b c" is allowed, secrets are not -----------

FLAG_EXAMPLE = 'pack: redact whole quoted values of CLI flags (--password "a b c")'


def test_commit_subject_keeps_prose_example_values():
    assert Redactor().redact_subject(FLAG_EXAMPLE) == FLAG_EXAMPLE
    r = Redactor()
    assert r.redact_subject('fix: password = "my pass phrase" example') == (
        'fix: password = "my pass phrase" example'
    )
    assert r.report.count == 0


@pytest.mark.parametrize(
    "subject",
    [
        'set password = "hunter2hunter2"',  # digits/random: not prose
        'use --password "hunter2 x"',
        'rotate --token "abc def ghi jkl mno"',  # five words: not a short example
        'password = "correct horse battery staple extra"',
        "use --password hunter2secret",  # unquoted flag
        "PASSWORD=hunter2hunter2",  # unquoted assignment
        f"leaked {GH}",  # provider token
        "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYKEY12",
        'cmd "x --password \\"hunter2secret\\""',
        "see https://user:s3cretpass@example.invalid/r.git",
    ],
)
def test_commit_subject_still_redacts_real_secrets(subject):
    r = Redactor()
    out = r.redact_subject(subject)
    assert "[REDACTED:" in out and r.report.count >= 1


def test_prose_exemption_is_scoped_to_subject_calls_only():
    r = Redactor()
    r.redact_subject(FLAG_EXAMPLE)
    assert r.prose_mode is False  # reset even after use
    # the very same text through the normal entry point is masked
    assert r.redact(FLAG_EXAMPLE) == (
        'pack: redact whole quoted values of CLI flags (--password "[REDACTED:secret-flag]")'
    )
    assert r.redact('password = "correct horse"') == 'password = "[REDACTED:secret-assignment]"'


def test_redact_pack_exempts_only_commit_subject():
    p = HandoffPack()
    p.git.recent_commits = [GitCommit(sha="a" * 40, subject=FLAG_EXAMPLE, author="Ann")]
    p.git.diff = '+run --password "a b c"'
    p.last_test_run = TestRun(command='pytest --password "a b c"', summary="ok", output_tail="")
    p.recent_messages = [Message(role="user", text='please use --password "a b c"')]
    p.warnings = ['saw --password "a b c"']
    redact_pack(p)
    assert p.git.recent_commits[0].subject == FLAG_EXAMPLE
    assert p.git.diff == '+run --password "[REDACTED:secret-flag]"'
    assert p.last_test_run.command == 'pytest --password "[REDACTED:secret-flag]"'
    assert p.recent_messages[0].text == 'please use --password "[REDACTED:secret-flag]"'
    assert p.warnings == ['saw --password "[REDACTED:secret-flag]"']
    assert p.redactions.count == 4


def test_redact_pack_still_masks_secrets_in_commit_subject():
    p = HandoffPack()
    p.git.recent_commits = [
        GitCommit(sha="b" * 40, subject=f"oops {GH} and PASSWORD=hunter2hunter2")
    ]
    redact_pack(p)
    subj = p.git.recent_commits[0].subject
    assert GH not in subj and "hunter2hunter2" not in subj and p.redactions.count == 2


def test_prose_mode_is_reset_when_redaction_raises(monkeypatch):
    r = Redactor()

    def boom(text):
        raise RuntimeError(text)

    monkeypatch.setattr(r, "redact", boom)
    with pytest.raises(RuntimeError):
        r.redact_subject("x")
    assert r.prose_mode is False


# ---- pass-through of quoted constants is triggered by the variable *name* only ------------------


@pytest.mark.parametrize(
    "text",
    [
        # the reviewer's regressions: value shape must not exempt a credential variable
        'password = "Summer-Time"',
        'password = "Correct-Horse-Battery"',
        'pwd = "Tr0ub4dor-3"',
        'password = "correct_horse"',
        'password = "/my/pass"',
        'secret = "x-y-z"',
        'api_key = "/etc/keys/prod.key"',
        # other credential names, whatever the value looks like
        'password = "db_password"',
        'ACCESS_TOKEN = "ACCESS_TOKEN"',
        'MY_SECRET = "X-Api-Key"',
        'db_pwd = "Summer-Time"',
        'API_KEY = "db_password"',
        'token = "a_b_c"',
        'CREDENTIALS = "X-Api-Key"',
        # CLI flags have no variable name at all
        '--token "X-Auth-Token"',
        '--password "/run/secrets/db_password"',
        '--api-key "/etc/hop/api_key.txt"',
        # escaped-quote form of a credential variable
        'cmd = "password = \\"Summer-Time\\""',
        # suffix-named variable but the value looks random / alphanumeric-mixed
        'SECRET_NAME = "Zm9vYmFyYmF6cXV4MTIz"',
        'TOKEN_NAME = "abc123def456"',
        'TOKEN_FILE = "wJalrXUtnFEMI+K7MDENG=bPxRfiCYKEY12"',
        'API_KEY_HEADER = "X-Api-Key-9f8e7d6c"',
    ],
)
def test_credential_named_variables_are_never_passed_through(text):
    out, rep = redact_text(text)
    assert "[REDACTED:" in out and rep.count >= 1, out


@pytest.mark.parametrize(
    "text",
    [
        'API_KEY_HEADER = "X-Api-Key"',
        'SECRET_NAME = "db_password"',
        'TOKEN_FILE = "/etc/tokens.txt"',
        'AUTH_TOKEN_HEADER: "X-Auth-Token"',
        'password_field = "MY_PASSWORD_FIELD"',
        'PASSWORD_ENV = "DB_PASSWORD"',
        'token_path = "~/.config/hop/token.json"',
        'secretName = "my db secret"',
        'apiKeyHeader = "X-Api-Key"',
        'TOKEN_URL = "https://auth.example.com/oauth/token"',
        '{"api_key_header": "X-Api-Key"}',
        '{\\"api_key_header\\": \\"X-Api-Key\\"}',
    ],
)
def test_suffix_named_variables_still_pass_through(text):
    out, rep = redact_text(text)
    assert out == text and rep.count == 0


def test_short_punctuated_quoted_values_are_redacted_but_tiny_ones_stay():
    assert redact_text('secret = "x-y-z"')[0] == 'secret = "[REDACTED:secret-assignment]"'
    assert redact_text('secret = "a_b_c"')[0] == 'secret = "[REDACTED:secret-assignment]"'
    assert redact_text('token = "xy-z"')[0] == 'token = "xy-z"'  # 4 chars: below the threshold
    assert redact_text('token = "abc"')[0] == 'token = "abc"'
    assert redact_text('password = "${a-b}"')[0] == 'password = "${a-b}"'


def test_pwd_is_recognised_as_a_secret_name_but_not_inside_other_words():
    assert redact_text('pwd = "Tr0ub4dor-3"')[0] == 'pwd = "[REDACTED:secret-assignment]"'
    assert redact_text('DB_PWD = "hunter2hunter2"')[0] == 'DB_PWD = "[REDACTED:secret-assignment]"'
    for text in ("OLDPWD=/home/me", 'OLDPWD="/home/me/dir"', "pwd = get_pwd()"):
        assert redact_text(text)[0] == text


# ---- URL credentials with an empty user name ---------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            'REDIS_URL = "redis://:hunter2secret@cache:6379"',
            'REDIS_URL = "redis://:[REDACTED:url-credentials]@cache:6379"',
        ),
        ("redis://:hunter2secret@cache:6379/0", "redis://:[REDACTED:url-credentials]@cache:6379/0"),
        (
            "mongodb+srv://:hunter2secret@cluster",
            "mongodb+srv://:[REDACTED:url-credentials]@cluster",
        ),
        # _URL suffix pass-through must not bypass the url-credentials rule
        (
            'SECRET_URL = "redis://:hunter2secret@cache:6379"',
            'SECRET_URL = "redis://:[REDACTED:url-credentials]@cache:6379"',
        ),
        (
            'DATABASE_URL = "postgres://user:pw@localhost/db"',
            'DATABASE_URL = "postgres://user:[REDACTED:url-credentials]@localhost/db"',
        ),
        # non-empty user name unchanged from before
        ('x="postgres://u:pw@h/db"', 'x="postgres://u:[REDACTED:url-credentials]@h/db"'),
    ],
)
def test_url_credentials_with_empty_user(text, expected):
    assert redact_text(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        "http://example.com",
        "https://example.com:8443/path",
        "https://a@b",  # user but no password
        "redis://cache:6379",
        'TOKEN_URL = "https://auth.example.com/oauth/token"',
    ],
)
def test_urls_without_credentials_are_untouched(text):
    assert redact_text(text)[0] == text


# ---- Bearer tokens -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            'AUTH_HEADER = "Bearer abc123def456ghi789"',
            'AUTH_HEADER = "Bearer [REDACTED:bearer-token]"',
        ),
        (
            "Authorization: Bearer abc123def456ghi789",
            "Authorization: Bearer [REDACTED:bearer-token]",
        ),
        (
            "authorization: bearer abc123def456ghi789",
            "authorization: bearer [REDACTED:bearer-token]",
        ),
        (
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789",
            "Authorization: Bearer [REDACTED:bearer-token]",
        ),
        (
            'curl -H "Authorization: Bearer abc123def456ghi789" https://x',
            'curl -H "Authorization: Bearer [REDACTED:bearer-token]" https://x',
        ),
    ],
)
def test_bearer_token_is_redacted_and_prefix_kept(text, expected):
    assert redact_text(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer ${TOKEN}",
        "Authorization: Bearer <token>",
        "Authorization: Bearer {{token}}",
        "Authorization: Bearer %TOKEN%",
        "Authorization: Bearer $TOKEN",
        "Bearer realm",
        "use Bearer authentication",  # long but letters only
        "Authorization: Bearer abc123",  # short mixed: below 8
    ],
)
def test_bearer_placeholders_and_prose_are_kept(text):
    assert redact_text(text)[0] == text


def test_bearer_and_url_rules_apply_in_commit_subjects_too():
    r = Redactor()
    assert r.redact_subject("fix REDIS_URL redis://:hunter2secret@h") == (
        "fix REDIS_URL redis://:[REDACTED:url-credentials]@h"
    )
    assert "abc123def456ghi789" not in r.redact_subject("Bearer abc123def456ghi789")


# ---- Slack incoming-webhook URLs -----------------------------------------------------------------

SLACK_HOOK_SECRET = "Xk29dLp0" + "Qz81mVtR" + "4nBs7YcE"  # synthetic, assembled at runtime


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            f"curl -X POST https://hooks.slack.com/services/T00000000/B00000000/{SLACK_HOOK_SECRET}",
            "curl -X POST https://hooks.slack.com/services/T00000000/B00000000/[REDACTED:slack-webhook]",
        ),
        (
            f'SLACK_WEBHOOK_URL="https://hooks.slack.com/services/T00000000/B00000000/{SLACK_HOOK_SECRET}"',
            'SLACK_WEBHOOK_URL="https://hooks.slack.com/services/T00000000/B00000000/[REDACTED:slack-webhook]"',
        ),
        (
            f"[hook](https://hooks.slack.com/services/T00000000/B00000000/{SLACK_HOOK_SECRET})",
            "[hook](https://hooks.slack.com/services/T00000000/B00000000/[REDACTED:slack-webhook])",
        ),
        (
            f"https://hooks.slack.com/workflows/T00000000/A00000000/111111111111/{SLACK_HOOK_SECRET}",
            "https://hooks.slack.com/workflows/T00000000/A00000000/111111111111/[REDACTED:slack-webhook]",
        ),
    ],
)
def test_slack_webhook_secret_segment_is_redacted(text, expected):
    out, rep = redact_text(text)
    assert out == expected
    assert SLACK_HOOK_SECRET not in out and rep.kinds.get("slack-webhook") == 1


@pytest.mark.parametrize(
    "text",
    [
        "see https://api.slack.com/messaging/webhooks for details",
        "https://hooks.slack.com/services/",
        "https://hooks.slack.com/services/T00000000/B00000000/",
        "https://hooks.slack.com/services/T00000000/B00000000/${SLACK_SECRET}",
        f"https://example.com/services/T00000000/B00000000/{SLACK_HOOK_SECRET}",
    ],
)
def test_slack_webhook_lookalikes_and_placeholders_are_kept(text):
    assert redact_text(text)[0] == text
