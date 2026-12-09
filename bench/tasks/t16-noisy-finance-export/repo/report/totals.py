"""Totals."""


def monthly(entries):
    out = {}
    for month, amount in entries:
        out[month] = out.get(month, 0.0) + amount
    return sorted(out.items())
