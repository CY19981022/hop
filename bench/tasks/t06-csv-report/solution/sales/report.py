"""Sales reporting."""

import csv


def summarize(path):
    totals, skipped = {}, 0
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            try:
                qty, price = int(row["qty"]), float(row["price"])
            except (ValueError, TypeError, KeyError):
                skipped += 1
                continue
            if qty <= 0:
                skipped += 1
                continue
            totals[row["category"]] = totals.get(row["category"], 0.0) + qty * price
    rows = sorted(((c, round(t, 2)) for c, t in totals.items()), key=lambda r: (-r[1], r[0]))
    return {"rows": rows, "skipped": skipped}
