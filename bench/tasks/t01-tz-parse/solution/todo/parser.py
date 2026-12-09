"""Due-date parsing for the todo app. All results are timezone-aware UTC."""

from datetime import datetime, timezone


def parse_due(s: str) -> datetime:
    """Parse an ISO-8601 timestamp; naive input is UTC; the result is normalised to UTC."""
    d = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)
