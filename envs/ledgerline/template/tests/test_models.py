from datetime import date
from decimal import Decimal

from ledgerline.models import Invoice, InvoiceStatus, LineItem


def make_invoice(status: InvoiceStatus) -> Invoice:
    return Invoice(
        id=1,
        number="INV-2026-0001",
        customer_id=1,
        currency="USD",
        issued_on=date(2026, 3, 1),
        due_on=date(2026, 3, 31),
        status=status,
        subtotal=Decimal("100.00"),
        tax=Decimal("4.00"),
        total=Decimal("104.00"),
    )


def test_line_item_amount_is_quantity_times_price():
    assert LineItem("Seat", 3, Decimal("19.99")).amount == Decimal("59.97")


def test_days_overdue_is_never_negative():
    invoice = make_invoice(InvoiceStatus.SENT)
    assert invoice.days_overdue(date(2026, 3, 20)) == 0
    assert invoice.days_overdue(date(2026, 4, 10)) == 10


def test_only_open_invoices_can_be_overdue():
    late = date(2026, 5, 1)
    assert make_invoice(InvoiceStatus.SENT).is_overdue(late)
    assert make_invoice(InvoiceStatus.PARTIALLY_PAID).is_overdue(late)
    assert not make_invoice(InvoiceStatus.PAID).is_overdue(late)
    assert not make_invoice(InvoiceStatus.VOID).is_overdue(late)
    assert not make_invoice(InvoiceStatus.SENT).is_overdue(date(2026, 3, 31))
