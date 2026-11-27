from decimal import Decimal

import pytest

from ledgerline.currency import (
    UnknownCurrency,
    convert,
    exponent,
    format_money,
    round_money,
)


def test_exponent_for_known_and_unknown_currencies():
    assert exponent("USD") == 2
    assert exponent("JPY") == 0
    with pytest.raises(UnknownCurrency):
        exponent("XTS")


def test_round_money_two_places():
    assert round_money(Decimal("10.004"), "USD") == Decimal("10.00")
    assert round_money(Decimal("10.006"), "USD") == Decimal("10.01")
    assert round_money(Decimal("7"), "EUR") == Decimal("7.00")


def test_round_money_half_cent_rounds_up():
    # Statements are rounded half-up: exact halves go away from zero.
    assert round_money(Decimal("0.125"), "USD") == Decimal("0.13")
    assert round_money(Decimal("2.5"), "JPY") == Decimal("3")


def test_round_money_zero_decimal_currency():
    rounded = round_money(Decimal("1234.4"), "JPY")
    assert rounded == Decimal("1234")
    assert rounded.as_tuple().exponent == 0


def test_convert_goes_through_usd():
    assert convert(Decimal("100.00"), "USD", "EUR") == Decimal("92.00")
    assert convert(Decimal("92.00"), "EUR", "USD") == Decimal("100.00")
    assert convert(Decimal("1000"), "JPY", "USD") == Decimal("6.67")
    with pytest.raises(UnknownCurrency):
        convert(Decimal("1"), "USD", "XTS")


def test_format_money():
    assert format_money(Decimal("1234.5"), "USD") == "$1,234.50"
    assert format_money(Decimal("1500"), "JPY") == "¥1,500"
    assert format_money(Decimal("-5"), "EUR") == "-€5.00"
