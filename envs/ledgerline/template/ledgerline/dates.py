"""Small date helpers. Nothing here reads the clock; callers pass dates in."""

import calendar
from datetime import date, timedelta


def parse_date(value: str) -> date:
    """Parse an ISO ``YYYY-MM-DD`` string."""
    return date.fromisoformat(value)


def add_days(start: date, days: int) -> date:
    return start + timedelta(days=days)


def days_between(start: date, end: date) -> int:
    """Whole days from ``start`` to ``end`` (negative if ``end`` is earlier)."""
    return (end - start).days


def end_of_month(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def month_key(day: date) -> str:
    """``2026-03`` style key used by the monthly reports."""
    return f"{day.year:04d}-{day.month:02d}"
