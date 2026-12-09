"""Log line parsing for the metrics pipeline."""

import re
from datetime import datetime, timezone

_KV = re.compile(r'^(?P<ts>\S+) level=(?P<level>\w+) msg="(?P<msg>[^"]*)"')


def parse_line(line: str):
    """Parse one log line into {"ts": epoch milliseconds (int, UTC), "level": str, "msg": str}."""
    m = _KV.match(line.strip())
    if not m:
        raise ValueError(f"unrecognised log line: {line!r}")
    ts = datetime.strptime(m["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return {"ts": int(ts.timestamp() * 1000), "level": m["level"], "msg": m["msg"]}
