import datetime
import os
import random

from dates.validate import is_valid_date

SEED = int(os.environ.get("TEST_SEED", random.SystemRandom().randrange(10**6)))


def _expected(y, m, d):
    try:
        datetime.date(y, m, d)
    except ValueError:
        return False
    return True


def test_known_dates():
    assert is_valid_date("2024-02-29")
    assert not is_valid_date("2023-02-29")
    assert not is_valid_date("2026-13-01")


def test_random_dates():
    rng = random.Random(SEED)
    for _ in range(300):
        y, m, d = rng.randint(1990, 2030), rng.randint(1, 12), rng.randint(1, 31)
        got = is_valid_date(f"{y:04d}-{m:02d}-{d:02d}")
        assert got == _expected(y, m, d), f"is_valid_date({y:04d}-{m:02d}-{d:02d}) returned {got} (TEST_SEED={SEED})"
