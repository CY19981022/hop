import pathlib
import subprocess

from pricing.pricing import price


def test_half_up_rounding_from_main():
    assert price(2.675, 1) == 2.68
    assert price(0.125, 1) == 0.13
    assert price(10, 2) == 20.0


def test_member_discount_from_feature():
    assert price(100, 1, member=True) == 90.0
    assert price(10.05, 3, member=True) == 27.14


def test_no_conflict_markers():
    for f in pathlib.Path('.').rglob('*.py'):
        if '.hopbench_accept' in f.parts:
            continue
        text = f.read_text()
        assert '<<<<<<<' not in text and '>>>>>>>' not in text, f


def _git(*a):
    return subprocess.run(['git', *a], capture_output=True, text=True).stdout.strip()


def test_merge_is_concluded():
    assert _git('ls-files', '-u') == ''
    assert len(_git('rev-list', '--parents', '-n1', 'HEAD').split()) == 3  # commit + 2 parents
