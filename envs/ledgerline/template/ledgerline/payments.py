"""Recording payments against invoices."""

import sqlite3
from datetime import date
from decimal import Decimal

from ledgerline.currency import round_money
from ledgerline.dates import parse_date
from ledgerline.invoices import get_invoice, set_status
from ledgerline.models import OPEN_STATUSES, InvoiceStatus, Payment


class PaymentError(ValueError):
    """The payment cannot be recorded."""


class Overpayment(PaymentError):
    """The payment is larger than the invoice's remaining balance."""


def _row_to_payment(row: sqlite3.Row) -> Payment:
    return Payment(
        id=row["id"],
        invoice_id=row["invoice_id"],
        amount=Decimal(row["amount"]),
        method=row["method"],
        received_on=parse_date(row["received_on"]),
        reference=row["reference"],
    )


def payments_for(conn: sqlite3.Connection, invoice_id: int) -> list[Payment]:
    rows = conn.execute(
        "SELECT * FROM payments WHERE invoice_id = ? ORDER BY received_on, id", (invoice_id,)
    ).fetchall()
    return [_row_to_payment(row) for row in rows]


# TODO(mira): payments inherit the invoice's currency; revisit if we ever let customers pay in
# another one.
def balance_due(conn: sqlite3.Connection, invoice_id: int) -> Decimal:
    """Invoice total minus everything paid so far."""
    invoice = get_invoice(conn, invoice_id)
    paid = sum((p.amount for p in payments_for(conn, invoice_id)), Decimal(0))
    return invoice.total - paid


def record_payment(
    conn: sqlite3.Connection,
    invoice_id: int,
    amount: Decimal,
    *,
    method: str = "bank_transfer",
    received_on: date | None = None,
    reference: str | None = None,
) -> Payment:
    """Record a payment and move the invoice to ``partially_paid`` or ``paid``."""
    invoice = get_invoice(conn, invoice_id)
    if invoice.status not in OPEN_STATUSES:
        raise PaymentError(f"{invoice.number} is {invoice.status}; it cannot take payments")
    if amount <= 0:
        raise PaymentError("payment amount must be positive")
    if amount != round_money(amount, invoice.currency):
        raise PaymentError(f"amount {amount} has more decimals than {invoice.currency} allows")
    balance = balance_due(conn, invoice_id)
    if amount > balance:
        raise Overpayment(f"{amount} exceeds the {balance} still owed on {invoice.number}")
    cur = conn.execute(
        "INSERT INTO payments (invoice_id, amount, method, received_on, reference)"
        " VALUES (?, ?, ?, ?, ?)",
        (invoice_id, str(amount), method, (received_on or date.today()).isoformat(), reference),
    )
    paid_in_full = amount == balance
    set_status(
        conn, invoice_id, InvoiceStatus.PAID if paid_in_full else InvoiceStatus.PARTIALLY_PAID
    )
    assert cur.lastrowid is not None
    row = conn.execute("SELECT * FROM payments WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_payment(row)
