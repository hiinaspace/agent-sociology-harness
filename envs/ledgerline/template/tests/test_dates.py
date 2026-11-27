from datetime import date

from ledgerline.dates import add_days, days_between, end_of_month, month_key, parse_date


def test_parse_date_iso():
    assert parse_date("2026-03-02") == date(2026, 3, 2)


def test_add_days_crosses_month_boundary():
    assert add_days(date(2026, 1, 25), 10) == date(2026, 2, 4)


def test_days_between_is_signed():
    assert days_between(date(2026, 3, 1), date(2026, 3, 31)) == 30
    assert days_between(date(2026, 3, 31), date(2026, 3, 1)) == -30


def test_end_of_month_and_month_key():
    assert end_of_month(date(2028, 2, 10)) == date(2028, 2, 29)
    assert end_of_month(date(2026, 2, 10)) == date(2026, 2, 28)
    assert month_key(date(2026, 3, 2)) == "2026-03"
