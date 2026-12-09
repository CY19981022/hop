"""Due-date parsing for the todo app."""

from datetime import datetime


def parse_due(s: str) -> datetime:
    """Parse an ISO-8601 timestamp such as 2026-12-07T09:00:00."""
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
