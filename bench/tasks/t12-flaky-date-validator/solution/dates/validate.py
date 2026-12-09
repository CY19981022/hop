"""Date validation (YYYY-MM-DD)."""

_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def is_valid_date(s: str) -> bool:
    parts = s.split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return False
    year, month, day = (int(p) for p in parts)
    if not 1 <= month <= 12:
        return False
    limit = _DAYS[month - 1] + (1 if month == 2 and _is_leap(year) else 0)
    return 1 <= day <= limit
