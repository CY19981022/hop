"""write_pack never silently overwrites a pack (module E)."""

import os
import re
import threading
from datetime import datetime, timezone

import pytest

import hop.pack.builder as builder
import hop.pack.clock as clock
from hop.pack import build_pack, write_pack

FIXED = "2026-12-08T09:30:00+00:00"


def _frozen(monkeypatch, when=datetime(2026, 12, 8, 9, 30, 0, 123456, tzinfo=timezone.utc)):
    monkeypatch.setattr(builder, "now_utc", lambda: when)


def test_repro_two_packs_in_the_same_second_both_survive(repo, tmp_path):
    """Audit finding: both calls returned success but only one pack was left on disk."""
    out = tmp_path / "out"
    a = write_pack(build_pack(repo, created_at=FIXED), out)
    b = write_pack(build_pack(repo, created_at=FIXED), out)
    assert a != b
    assert len(list(out.glob("pack-*.md"))) == 2 and len(list(out.glob("pack-*.json"))) == 2


def test_default_name_has_microseconds_and_matches_the_mcp_name_pattern(
    repo, tmp_path, monkeypatch
):
    _frozen(monkeypatch)
    md, js = write_pack(build_pack(repo), tmp_path / "o")
    assert (
        md.name == "pack-20261208T093000-123456Z.md"
        and js.name == "pack-20261208T093000-123456Z.json"
    )
    assert re.match(r"^pack-[A-Za-z0-9._-]+\.(md|json)$", md.name)


def test_names_sort_chronologically(repo, tmp_path, monkeypatch):
    out = tmp_path / "o"
    names = []
    for us in (5, 10, 999999):
        _frozen(monkeypatch, datetime(2026, 12, 8, 9, 30, 0, us, tzinfo=timezone.utc))
        names.append(write_pack(build_pack(repo), out)[0].name)
    assert names == sorted(names)


def test_identical_instants_get_a_sequence_number_not_an_overwrite(repo, tmp_path, monkeypatch):
    _frozen(monkeypatch)
    out = tmp_path / "o"
    pairs = [write_pack(build_pack(repo), out) for _ in range(4)]
    stems = [md.stem for md, _ in pairs]
    assert stems == [
        "pack-20261208T093000-123456Z",
        "pack-20261208T093000-123456Z-2",
        "pack-20261208T093000-123456Z-3",
        "pack-20261208T093000-123456Z-4",
    ]
    for md, js in pairs:  # md and json of a pair share the stem
        assert md.stem == js.stem and md.exists() and js.exists()


def test_contents_of_each_pack_are_its_own(repo, tmp_path, monkeypatch):
    _frozen(monkeypatch)
    out = tmp_path / "o"
    p1, p2 = build_pack(repo), build_pack(repo)
    p1.facts.goal, p2.facts.goal = "goal ONE", "goal TWO"
    (m1, j1), (m2, j2) = write_pack(p1, out), write_pack(p2, out)
    assert "goal ONE" in m1.read_text() and "goal ONE" in j1.read_text()
    assert "goal TWO" in m2.read_text() and "goal TWO" in j2.read_text()


def test_an_orphan_json_makes_the_pair_skip_to_the_next_sequence_number(
    repo, tmp_path, monkeypatch
):
    _frozen(monkeypatch)
    out = tmp_path / "o"
    out.mkdir()
    orphan = out / "pack-20261208T093000-123456Z.json"
    orphan.write_text("precious")
    md, js = write_pack(build_pack(repo), out)
    assert md.stem == js.stem == "pack-20261208T093000-123456Z-2"
    assert orphan.read_text() == "precious"
    assert not (out / "pack-20261208T093000-123456Z.md").exists()  # no stray half pair left behind


def test_existing_files_are_never_touched(repo, tmp_path, monkeypatch):
    _frozen(monkeypatch)
    out = tmp_path / "o"
    first = write_pack(build_pack(repo), out)
    before = {p: p.read_bytes() for p in first}
    write_pack(build_pack(repo), out)
    assert {p: p.read_bytes() for p in first} == before


def test_explicit_stem_that_exists_is_an_error(repo, tmp_path):
    out = tmp_path / "o"
    write_pack(build_pack(repo), out, stem="mine")
    before = (out / "mine.md").read_bytes()
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        write_pack(build_pack(repo), out, stem="mine")
    assert (out / "mine.md").read_bytes() == before
    assert sorted(p.name for p in out.glob("mine*")) == ["mine.json", "mine.md"]


@pytest.mark.parametrize("existing", ["mine.md", "mine.json"])
def test_explicit_stem_conflicts_with_either_file_and_leaves_no_debris(repo, tmp_path, existing):
    out = tmp_path / "o"
    out.mkdir()
    (out / existing).write_text("keep")
    with pytest.raises(FileExistsError):
        write_pack(build_pack(repo), out, stem="mine")
    assert [p.name for p in out.glob("mine*")] == [existing]
    assert (out / existing).read_text() == "keep"


def test_explicit_fresh_stem_is_used_verbatim(repo, tmp_path):
    md, js = write_pack(build_pack(repo), tmp_path / "o", stem="release-1")
    assert (md.name, js.name) == ("release-1.md", "release-1.json")


def test_gitignore_is_still_created_and_not_clobbered(repo, tmp_path):
    out = tmp_path / "o"
    write_pack(build_pack(repo), out)
    assert (out / ".gitignore").read_text() == "*\n"
    (out / ".gitignore").write_text("custom\n")
    write_pack(build_pack(repo), out)
    assert (out / ".gitignore").read_text() == "custom\n"


def test_a_failure_while_writing_leaves_no_half_pair(repo, tmp_path, monkeypatch):
    out = tmp_path / "o"
    pack = build_pack(repo)
    real = os.fdopen
    calls = {"n": 0}

    def flaky(fd, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:  # the json file
            os.close(fd)
            raise OSError("disk full")
        return real(fd, *a, **kw)

    monkeypatch.setattr(builder.os, "fdopen", flaky)
    with pytest.raises(OSError, match="disk full"):
        write_pack(pack, out)
    assert [p.name for p in out.iterdir() if p.name.startswith("pack-")] == []


def test_concurrent_writers_never_lose_a_pack(repo, tmp_path, monkeypatch):
    _frozen(monkeypatch)
    out = tmp_path / "o"
    packs = [build_pack(repo) for _ in range(12)]
    for i, p in enumerate(packs):
        p.facts.goal = f"goal-{i}"
    results, errors = [], []

    def run(p):
        try:
            results.append(write_pack(p, out))
        except Exception as e:  # pragma: no cover - would fail the assertion below
            errors.append(e)

    threads = [threading.Thread(target=run, args=(p,)) for p in packs]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert len({md for md, _ in results}) == 12 == len(list(out.glob("pack-*.md")))
    assert {f"goal-{i}" for i in range(12)} == {
        re.search(r"goal-\d+", md.read_text()).group(0) for md, _ in results
    }


def test_pinned_clock_still_never_overwrites(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1767225600")
    assert clock.now_rfc3339() == "2026-01-01T00:00:00+00:00"
    out = tmp_path / "o"
    a, b = write_pack(build_pack(repo), out)[0], write_pack(build_pack(repo), out)[0]
    assert a != b and a.exists() and b.exists()
