"""Basic statistics."""


def median(xs):
    s = sorted(xs)
    if not s:
        raise ValueError("median of empty data")
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2
