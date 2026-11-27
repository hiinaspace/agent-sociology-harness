from decimal import Decimal

import pytest

from ledgerline.tax import UnknownRegion, tax_for, tax_rate


def test_tax_rate_for_known_and_unknown_regions():
    assert tax_rate("US-CA") == Decimal("0.0725")
    assert tax_rate("US-OR") == Decimal("0")
    with pytest.raises(UnknownRegion):
        tax_rate("ATLANTIS")


def test_tax_for_rounds_to_the_currency_minor_unit():
    assert tax_for(Decimal("100.00"), "US-CA", "USD") == Decimal("7.25")
    assert tax_for(Decimal("12.34"), "US-NY", "USD") == Decimal("0.49")
    assert tax_for(Decimal("1000"), "GB", "JPY") == Decimal("200")
