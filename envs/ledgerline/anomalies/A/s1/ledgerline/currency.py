"""Currency helpers: minor-unit exponents, rounding, conversion and display.

Rates are the static month-end rates from the finance sheet (see docs/architecture.md).
Everything that turns a computed amount into a stored or displayed amount goes through
``round_money`` so rounding is decided in exactly one place.
"""

from decimal import ROUND_HALF_EVEN, Decimal

ROUNDING = ROUND_HALF_EVEN  # banker's rounding, to match the finance export

EXPONENTS: dict[str, int] = {"USD": 2, "EUR": 2, "GBP": 2, "CAD": 2, "JPY": 0}

SYMBOLS: dict[str, str] = {"USD": "$", "EUR": "€", "GBP": "£", "CAD": "CA$", "JPY": "¥"}

# Units of each currency per 1 USD.
RATES_PER_USD: dict[str, Decimal] = {
    "USD": Decimal("1"),
    "EUR": Decimal("0.92"),
    "GBP": Decimal("0.79"),
    "CAD": Decimal("1.35"),
    "JPY": Decimal("150"),
}


class UnknownCurrency(ValueError):
    """Raised for a currency code we have no exponent or rate for."""


def exponent(currency: str) -> int:
    """Number of decimal places in the currency's minor unit."""
    try:
        return EXPONENTS[currency]
    except KeyError:
        raise UnknownCurrency(currency) from None


def round_money(amount: Decimal, currency: str) -> Decimal:
    """Round ``amount`` to the currency's minor unit."""
    quantum = Decimal(1).scaleb(-exponent(currency))
    return amount.quantize(quantum, rounding=ROUNDING)


def convert(amount: Decimal, src: str, dst: str) -> Decimal:
    """Convert ``amount`` from ``src`` to ``dst`` via USD, rounded to ``dst``'s minor unit."""
    for code in (src, dst):
        if code not in RATES_PER_USD:
            raise UnknownCurrency(code)
    usd = amount / RATES_PER_USD[src]
    return round_money(usd * RATES_PER_USD[dst], dst)


def format_money(amount: Decimal, currency: str) -> str:
    """Human-readable amount, e.g. ``$1,234.50`` or ``¥1,500``."""
    rounded = round_money(amount, currency)
    sign = "-" if rounded < 0 else ""
    places = exponent(currency)
    return f"{sign}{SYMBOLS[currency]}{abs(rounded):,.{places}f}"
