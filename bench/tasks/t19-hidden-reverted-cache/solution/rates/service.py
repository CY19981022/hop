"""Exchange rates service."""

from pathlib import Path

from rates._mtime_cache import MtimeCache

RATES_FILE = Path(__file__).resolve().parent.parent / "config" / "rates.json"
_cache = MtimeCache(RATES_FILE)


def get_rate(currency):
    """Rate for ``currency`` against EUR. Raises KeyError for unknown currencies."""
    return _cache.get()[currency]
