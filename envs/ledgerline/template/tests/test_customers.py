import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ledgerline.customers import (
    CustomerNotFound,
    DuplicateEmail,
    create_customer,
    find_by_email,
    get_customer,
    list_customers,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_create_customer_applies_settings_defaults_unless_overridden(conn):
    customer = create_customer(
        conn, "  Acme Tools  ", "billing@acme.example", now=datetime(2026, 3, 2, tzinfo=UTC)
    )
    assert customer.name == "Acme Tools"
    assert customer.currency == "USD"
    assert customer.tax_region == "US-NY"
    assert customer.created_at == "2026-03-02T00:00:00+00:00"
    other = create_customer(conn, "Kestrel", "ap@kestrel.example", currency="EUR", tax_region="DE")
    assert (other.currency, other.tax_region) == ("EUR", "DE")


def test_create_customer_rejects_bad_input(conn):
    for name, email in [("", "a@b.example"), ("   ", "a@b.example"), ("Ann", "nope")]:
        with pytest.raises(ValueError):
            create_customer(conn, name, email)


def test_duplicate_email_is_rejected(conn, customer):
    with pytest.raises(DuplicateEmail):
        create_customer(conn, "Someone Else", customer.email)


def test_get_and_find_customer(conn, customer):
    assert get_customer(conn, customer.id) == customer
    assert find_by_email(conn, "billing@acme.example") == customer
    with pytest.raises(CustomerNotFound):
        get_customer(conn, 999)
    with pytest.raises(CustomerNotFound):
        find_by_email(conn, "nobody@acme.example")


def test_list_customers_is_sorted_by_name(conn):
    for row in json.loads((FIXTURES / "sample_customers.json").read_text()):
        create_customer(conn, row["name"], row["email"], currency=row["currency"])
    names = [c.name for c in list_customers(conn)]
    assert names == ["Brightside Dental", "Kestrel Logistics GmbH", "Northwind Traders"]
