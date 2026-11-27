from datetime import date
from decimal import Decimal

import pytest
from ledgerline.customers import create_customer
from ledgerline.invoices import (
    InvoiceNotFound,
    InvoiceStateError,
    compute_totals,
    create_invoice,
    get_invoice,
    get_invoice_by_number,
    list_invoices,
    mark_sent,
    void_invoice,
)
from ledgerline.models import InvoiceStatus, LineItem


def one_item(price: str = "100.00") -> list[LineItem]:
    return [LineItem("Platform fee", 1, Decimal(price))]


def test_compute_totals_rounds_each_line_then_adds_tax():
    items = [LineItem("Platform fee", 1, Decimal("100.00")), LineItem("Seat", 2, Decimal("20.00"))]
    assert compute_totals(items, "USD", "US-NY") == (
        Decimal("140.00"),
        Decimal("5.60"),
        Decimal("145.60"),
    )


def test_create_invoice_starts_as_draft_with_totals(invoice):
    assert invoice.status is InvoiceStatus.DRAFT
    assert (invoice.subtotal, invoice.tax, invoice.total) == (
        Decimal("140.00"),
        Decimal("5.60"),
        Decimal("145.60"),
    )
    assert [item.description for item in invoice.items] == ["Platform fee", "Extra seat"]


def test_invoice_numbers_are_sequential_and_restart_each_year(conn, customer):
    first = create_invoice(conn, customer.id, one_item(), issued_on=date(2026, 3, 2))
    second = create_invoice(conn, customer.id, one_item(), issued_on=date(2026, 3, 9))
    next_year = create_invoice(conn, customer.id, one_item(), issued_on=date(2027, 1, 4))
    assert [first.number, second.number, next_year.number] == [
        "INV-2026-0001",
        "INV-2026-0002",
        "INV-2027-0001",
    ]


def test_due_date_uses_default_terms_unless_overridden(conn, customer):
    default = create_invoice(conn, customer.id, one_item(), issued_on=date(2026, 3, 2))
    short = create_invoice(conn, customer.id, one_item(), issued_on=date(2026, 3, 2), terms_days=10)
    assert default.due_on == date(2026, 4, 1)
    assert short.due_on == date(2026, 3, 12)


def test_invoice_uses_customer_currency_and_tax_region(conn):
    customer = create_customer(
        conn, "Kestrel", "ap@kestrel.example", currency="EUR", tax_region="DE"
    )
    invoice = create_invoice(conn, customer.id, one_item(), issued_on=date(2026, 3, 2))
    assert invoice.currency == "EUR"
    assert (invoice.tax, invoice.total) == (Decimal("19.00"), Decimal("119.00"))


def test_tax_rounds_half_cent_up(conn):
    customer = create_customer(conn, "Pacific Supply", "ap@pacific.example", tax_region="US-CA")
    invoice = create_invoice(conn, customer.id, one_item("10.00"), issued_on=date(2026, 3, 2))
    assert invoice.tax == Decimal("0.73")
    assert invoice.total == Decimal("10.73")


def test_create_invoice_requires_items(conn, customer):
    with pytest.raises(ValueError):
        create_invoice(conn, customer.id, [], issued_on=date(2026, 3, 2))


def test_lookup_by_id_and_number(conn, invoice):
    assert get_invoice(conn, invoice.id) == invoice
    assert get_invoice_by_number(conn, invoice.number) == invoice
    with pytest.raises(InvoiceNotFound):
        get_invoice(conn, 999)
    with pytest.raises(InvoiceNotFound):
        get_invoice_by_number(conn, "INV-1999-0001")


def test_list_invoices_filters_by_status_and_customer(conn, customer, invoice):
    other = create_customer(conn, "Other Co", "ap@other.example")
    second = create_invoice(conn, other.id, one_item(), issued_on=date(2026, 3, 3))
    mark_sent(conn, second.id)
    assert [i.id for i in list_invoices(conn)] == [invoice.id, second.id]
    assert [i.id for i in list_invoices(conn, status=InvoiceStatus.SENT)] == [second.id]
    assert [i.id for i in list_invoices(conn, customer_id=customer.id)] == [invoice.id]


def test_mark_sent_only_works_on_drafts(conn, invoice):
    assert mark_sent(conn, invoice.id).status is InvoiceStatus.SENT
    with pytest.raises(InvoiceStateError):
        mark_sent(conn, invoice.id)


def test_void_draft_ok_but_paid_invoice_rejected(conn, invoice, sent_invoice):
    from ledgerline.payments import record_payment

    record_payment(conn, sent_invoice.id, Decimal("145.60"))
    with pytest.raises(InvoiceStateError):
        void_invoice(conn, sent_invoice.id)
    fresh = create_invoice(conn, invoice.customer_id, one_item(), issued_on=date(2026, 3, 3))
    assert void_invoice(conn, fresh.id).status is InvoiceStatus.VOID
