"""Log line parsing for the metrics pipeline."""

import re
from datetime import datetime, timezone

_BRACKET = re.compile(r"^\[(?P<ts>[^\]]+)\] (?P<level>[A-Z]+) (?P<msg>.*)$")
_KV = re.compile(r'^(?P<ts>\S+) level=(?P<level>\w+) msg="(?P<msg>[^"]*)"')


def parse_line(line: str):
    """Parse one log line into {"ts": epoch milliseconds (int, UTC), "level": str, "msg": str}."""
    b = _BRACKET.match(line.strip())
    if b:
        ts = datetime.strptime(b["ts"], "%d/%b/%Y:%H:%M:%S %z")
        return {"ts": ts, "level": b["level"], "msg": b["msg"]}
    m = _KV.match(line.strip())
    if not m:
        raise ValueError(f"unrecognised log line: {line!r}")
    ts = datetime.strptime(m["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return {"ts": int(ts.timestamp() * 1000), "level": m["level"], "msg": m["msg"]}
