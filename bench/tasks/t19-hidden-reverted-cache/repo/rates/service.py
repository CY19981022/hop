"""Exchange rates service."""

import json
from pathlib import Path

RATES_FILE = Path(__file__).resolve().parent.parent / "config" / "rates.json"


def _load():
    with open(RATES_FILE, encoding="utf-8") as f:
        return json.load(f)


def get_rate(currency):
    """Rate for ``currency`` against EUR. Raises KeyError for unknown currencies."""
    return _load()[currency]
