from netkit.ratelimit import RateLimiter


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_bucket_starts_full_and_refills():
    c = Clock()
    rl = RateLimiter(rate=2, capacity=3, clock=c)
    assert [rl.allow() for _ in range(4)] == [True, True, True, False]
    c.t += 0.5
    assert rl.allow() is True
    assert rl.allow() is False


def test_refill_is_capped_at_capacity():
    c = Clock()
    rl = RateLimiter(rate=2, capacity=3, clock=c)
    for _ in range(3):
        rl.allow()
    c.t += 1000
    assert [rl.allow() for _ in range(4)] == [True, True, True, False]


def test_cost_and_refusal_does_not_consume():
    c = Clock()
    rl = RateLimiter(rate=1, capacity=3, clock=c)
    assert rl.allow(cost=2) is True
    assert rl.allow(cost=2) is False
    assert rl.allow() is True
    assert rl.allow() is False
