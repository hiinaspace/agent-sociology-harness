from datetime import date
from decimal import Decimal

import pytest

from ledgerline.customers import create_customer
from ledgerline.invoices import create_invoice, get_invoice, mark_sent
from ledgerline.models import InvoiceStatus, LineItem
from ledgerline.payments import (
    Overpayment,
    PaymentError,
    balance_due,
    payments_for,
    record_payment,
)


def test_full_payment_marks_invoice_paid(conn, sent_invoice):
    payment = record_payment(
        conn, sent_invoice.id, Decimal("145.60"), method="card", received_on=date(2026, 3, 10)
    )
    assert (payment.method, payment.received_on) == ("card", date(2026, 3, 10))
    assert balance_due(conn, sent_invoice.id) == Decimal("0.00")
    assert get_invoice(conn, sent_invoice.id).status is InvoiceStatus.PAID


def test_partial_payments_accumulate(conn, sent_invoice):
    record_payment(conn, sent_invoice.id, Decimal("45.60"), received_on=date(2026, 3, 10))
    assert get_invoice(conn, sent_invoice.id).status is InvoiceStatus.PARTIALLY_PAID
    assert balance_due(conn, sent_invoice.id) == Decimal("100.00")
    record_payment(conn, sent_invoice.id, Decimal("100.00"), received_on=date(2026, 3, 11))
    assert get_invoice(conn, sent_invoice.id).status is InvoiceStatus.PAID
    assert [p.amount for p in payments_for(conn, sent_invoice.id)] == [
        Decimal("45.60"),
        Decimal("100.00"),
    ]


def test_overpayment_is_rejected_and_not_recorded(conn, sent_invoice):
    with pytest.raises(Overpayment):
        record_payment(conn, sent_invoice.id, Decimal("145.61"))
    assert payments_for(conn, sent_invoice.id) == []
    assert get_invoice(conn, sent_invoice.id).status is InvoiceStatus.SENT


def test_invalid_payments_are_rejected(conn, invoice):
    with pytest.raises(PaymentError):  # drafts cannot take payments
        record_payment(conn, invoice.id, Decimal("10.00"))
    mark_sent(conn, invoice.id)
    for amount in (Decimal("0"), Decimal("-5.00"), Decimal("10.005")):
        with pytest.raises(PaymentError):
            record_payment(conn, invoice.id, amount)


def test_zero_decimal_currency_requires_whole_units(conn):
    customer = create_customer(
        conn, "Sakura KK", "ap@sakura.example", currency="JPY", tax_region="DE"
    )
    invoice = create_invoice(
        conn, customer.id, [LineItem("Licence", 1, Decimal("1000"))], issued_on=date(2026, 3, 2)
    )
    mark_sent(conn, invoice.id)
    assert invoice.currency == "JPY"
    with pytest.raises(PaymentError):
        record_payment(conn, invoice.id, Decimal("100.5"))
    record_payment(conn, invoice.id, Decimal("1190"))
    assert balance_due(conn, invoice.id) == Decimal("0")
