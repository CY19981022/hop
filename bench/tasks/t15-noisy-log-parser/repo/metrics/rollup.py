"""Roll-ups over parsed lines."""


def per_level(records):
    out = {}
    for r in records:
        if r is None:
            continue
        out[r["level"]] = out.get(r["level"], 0) + 1
    return out
