from datetime import date
from decimal import Decimal

from ledgerline.customers import create_customer
from ledgerline.invoices import create_invoice, mark_sent
from ledgerline.models import LineItem
from ledgerline.payments import record_payment
from ledgerline.reports import (
    _aging_bucket,
    aging_report,
    outstanding_by_customer,
    revenue_by_month,
)

AS_OF = date(2026, 6, 30)


def sent_invoice_due(conn, customer, due_on: date, price: str = "100.00"):
    """Invoice (total price * 1.04) that falls due exactly on ``due_on``."""
    invoice = create_invoice(
        conn, customer.id, [LineItem("Service", 1, Decimal(price))], issued_on=due_on, terms_days=0
    )
    return mark_sent(conn, invoice.id)


def test_aging_bucket_boundaries():
    expected = {
        -5: "current",
        0: "current",
        1: "1-30",
        30: "1-30",
        31: "31-60",
        60: "31-60",
        61: "61+",
    }
    assert {days: _aging_bucket(days) for days in expected} == expected


def test_aging_report_groups_open_balances(conn, customer):
    sent_invoice_due(conn, customer, date(2026, 7, 15))
    sent_invoice_due(conn, customer, date(2026, 6, 10))
    sent_invoice_due(conn, customer, date(2026, 5, 15), price="200.00")
    sent_invoice_due(conn, customer, date(2026, 3, 1))
    report = aging_report(conn, AS_OF)
    assert report == {
        "current": Decimal("104.00"),
        "1-30": Decimal("104.00"),
        "31-60": Decimal("208.00"),
        "61+": Decimal("104.00"),
    }


def test_aging_report_skips_paid_and_counts_only_remaining_balance(conn, customer):
    paid = sent_invoice_due(conn, customer, date(2026, 6, 10))
    partial = sent_invoice_due(conn, customer, date(2026, 6, 12))
    record_payment(conn, paid.id, Decimal("104.00"), received_on=date(2026, 6, 20))
    record_payment(conn, partial.id, Decimal("4.00"), received_on=date(2026, 6, 20))
    assert aging_report(conn, AS_OF)["1-30"] == Decimal("100.00")


def test_revenue_by_month_sums_payments_for_the_year(conn, customer):
    first = sent_invoice_due(conn, customer, date(2026, 1, 10))
    second = sent_invoice_due(conn, customer, date(2026, 1, 20))
    record_payment(conn, first.id, Decimal("50.00"), received_on=date(2026, 1, 12))
    record_payment(conn, first.id, Decimal("54.00"), received_on=date(2026, 1, 30))
    record_payment(conn, second.id, Decimal("104.00"), received_on=date(2026, 3, 2))
    assert revenue_by_month(conn, 2026) == {
        "2026-01": Decimal("104.00"),
        "2026-03": Decimal("104.00"),
    }
    assert revenue_by_month(conn, 2025) == {}


def test_outstanding_by_customer_is_largest_first(conn, customer):
    other = create_customer(conn, "Other Co", "ap@other.example")
    sent_invoice_due(conn, customer, date(2026, 6, 1), price="100.00")
    sent_invoice_due(conn, other, date(2026, 6, 1), price="300.00")
    assert outstanding_by_customer(conn) == {
        "ap@other.example": Decimal("312.00"),
        "billing@acme.example": Decimal("104.00"),
    }
