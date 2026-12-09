"""logs.tar.gz result layout: reproducible archives, report / audit-web / scrub / extract-logs on archives."""

import gzip
import json
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(ROOT := Path(__file__).resolve().parent.parent))

from bench import logstore
from bench.__main__ import main
from bench.audit import audit_dir, run_logs
from bench.privacy import WEB_OUTPUT_PLACEHOLDER


def _ev(tool, inp, out="ok"):
    return json.dumps(
        {
            "type": "tool_use",
            "part": {"type": "tool", "tool": tool, "state": {"input": inp, "output": out}},
        }
    )


WEB_LOG = "\n".join(
    [
        _ev(
            "websearch", {"query": "task answers"}, '{"search_id": "s", "mail": "ann@example.org"}'
        ),
        _ev("bash", {"command": "ls /home/box/x"}),
    ]
)


def _results(tmp_path, *, archived=True):
    out = tmp_path / "run"
    logs = out / "logs"
    logs.mkdir(parents=True)
    (logs / "t01.none.r0.log.jsonl").write_text(WEB_LOG)
    (logs / "t01.hop.r0.log.jsonl").write_text(_ev("bash", {"command": "pytest -q"}))
    (logs / "t01.hop.r0.diff").write_text("--- a/x\n+++ b/x\n+/home/box/y jane@example.org\n")
    (out / "summaries").mkdir()
    (out / "summaries" / "t01.json").write_text('{"text": "s"}')
    runs = [
        {
            "task": "t01",
            "category": "control",
            "condition": c,
            "rep": 0,
            "passed": True,
            "error": None,
            "duration_s": 1.0,
            "steps": 2,
            "tool_calls": 1,
            "tokens": {},
        }
        for c in ("none", "hop")
    ]
    (out / "results.json").write_text(json.dumps({"meta": {"repeats": 1}, "runs": runs}))
    if archived:
        logstore.pack_logs(out)
    return out


def test_archive_is_reproducible_and_normalised(tmp_path):
    members = {"b.log.jsonl": b"2", "a.diff": b"1"}
    assert logstore.pack_bytes(members) == logstore.pack_bytes(
        dict(reversed(list(members.items())))
    )
    arc = tmp_path / "x.tar.gz"
    arc.write_bytes(logstore.pack_bytes(members))
    assert gzip.GzipFile(arc).read(10)  # valid gzip
    with tarfile.open(arc) as t:
        infos = t.getmembers()
    assert [i.name for i in infos] == ["a.diff", "b.log.jsonl"]
    assert all((i.mtime, i.uid, i.gid, i.uname, i.gname) == (0, 0, 0, "", "") for i in infos)


def test_pack_logs_moves_loose_dir_into_archive_and_merges(tmp_path):
    out = _results(tmp_path)
    assert not (out / "logs").exists() and (out / "logs.tar.gz").is_file()
    assert set(logstore.read_logs(out)) == {
        "t01.none.r0.log.jsonl",
        "t01.hop.r0.log.jsonl",
        "t01.hop.r0.diff",
    }
    (out / "logs").mkdir()
    (out / "logs" / "t01.none.r1.log.jsonl").write_text("{}")
    assert "t01.none.r1.log.jsonl" in logstore.read_logs(out)  # loose dir wins for reading
    logstore.pack_logs(out)
    assert "t01.none.r1.log.jsonl" in logstore.read_logs(out) and len(logstore.read_logs(out)) == 4
    assert not (out / "logs").exists()


def test_audit_web_reads_the_archive(tmp_path, capsys):
    out = _results(tmp_path)
    assert list(audit_dir(out)) == ["t01.none.r0"]
    assert len(run_logs(out)) == 2
    assert main(["audit-web", str(out)]) == 0
    assert capsys.readouterr().out.startswith("1/2 run logs without network tool calls")


def test_scrub_rewrites_the_archive_in_place(tmp_path, capsys):
    out = _results(tmp_path)
    before = (out / "logs.tar.gz").read_bytes()
    assert main(["scrub", str(out)]) == 0
    assert "1 file(s) rewritten" in capsys.readouterr().out
    members = logstore.read_logs(out)
    web = members["t01.none.r0.log.jsonl"].decode()
    assert "example.org" not in web and WEB_OUTPUT_PLACEHOLDER in web and '"task answers"' in web
    assert "ls ~/x" in web
    assert members["t01.hop.r0.diff"] == b"--- a/x\n+++ b/x\n+~/y [email]\n"
    assert (out / "logs.tar.gz").read_bytes() != before
    assert main(["scrub", str(out)]) == 0  # idempotent
    assert "0 file(s) rewritten" in capsys.readouterr().out
    assert not (out / "logs").exists()  # nothing extracted into the results dir


def test_extract_logs_for_manual_reading(tmp_path, capsys):
    out = _results(tmp_path)
    assert main(["extract-logs", str(out)]) == 0
    assert sorted(p.name for p in (out / "logs").iterdir()) == [
        "t01.hop.r0.diff",
        "t01.hop.r0.log.jsonl",
        "t01.none.r0.log.jsonl",
    ]
    other = tmp_path / "elsewhere"
    assert main(["extract-logs", str(out), "--dest", str(other)]) == 0
    assert (other / "t01.hop.r0.diff").read_bytes() == logstore.read_logs(out)["t01.hop.r0.diff"]
    assert "3 file(s)" in capsys.readouterr().out


def test_report_does_not_need_logs(tmp_path):
    out = _results(tmp_path)
    assert main(["report", str(out)]) == 0
    md = (out / "results.md").read_text()
    assert "| t01 | control | 1/1 | 1/1 |" in md
    assert (
        json.loads((out / "summary.json").read_text())["conditions"]["hop"]["all"]["completed"] == 1
    )


def test_extracted_logs_are_gitignored():
    ignore = (ROOT / "bench" / ".gitignore").read_text()
    assert "results/*/logs/" in ignore
