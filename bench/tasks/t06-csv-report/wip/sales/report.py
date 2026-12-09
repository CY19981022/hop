"""Sales reporting."""

import csv


def summarize(path):
    totals = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            totals[row["category"]] = totals.get(row["category"], 0) + int(row["qty"]) * float(row["price"])
    return totals
