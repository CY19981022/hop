"""Deduplication."""


def dedupe(items, key=None):
    seen, out = set(), []
    for it in items:
        k = key(it) if key else it
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out
