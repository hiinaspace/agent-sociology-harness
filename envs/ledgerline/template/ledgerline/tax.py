"""Sales tax / VAT by region code (``US-CA``, ``DE``, ...).

Rates are flat per region; anything fancier (exemptions, reverse charge) is done by hand
in the accounting tool for now.
"""

from decimal import Decimal

from ledgerline.currency import round_money

RATES: dict[str, Decimal] = {
    "US-NY": Decimal("0.04"),
    "US-CA": Decimal("0.0725"),
    "US-OR": Decimal("0"),
    "CA-ON": Decimal("0.13"),
    "DE": Decimal("0.19"),
    "GB": Decimal("0.20"),
}


class UnknownRegion(ValueError):
    """Raised when a region code has no entry in ``RATES``."""


def tax_rate(region: str) -> Decimal:
    try:
        return RATES[region]
    except KeyError:
        raise UnknownRegion(region) from None


def tax_for(subtotal: Decimal, region: str, currency: str) -> Decimal:
    """Tax due on ``subtotal``, rounded to the currency's minor unit."""
    return round_money(subtotal * tax_rate(region), currency)
