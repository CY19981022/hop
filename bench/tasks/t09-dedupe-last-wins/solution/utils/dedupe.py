"""Deduplication: first-appearance order, last value wins."""


def dedupe(items, key=None):
    out = {}
    for it in items:
        out[key(it) if key else it] = it
    return list(out.values())
