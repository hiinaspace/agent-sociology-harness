"""Invoice creation, lookup and state changes."""

import sqlite3
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from ledgerline.config import get_settings
from ledgerline.currency import round_money
from ledgerline.customers import get_customer
from ledgerline.dates import add_days, parse_date
from ledgerline.models import Invoice, InvoiceStatus, LineItem
from ledgerline.tax import tax_for


class InvoiceNotFound(LookupError):
    """No invoice with the requested id or number."""


class InvoiceStateError(ValueError):
    """The requested change is not allowed from the invoice's current status."""


def compute_totals(
    items: Sequence[LineItem], currency: str, tax_region: str
) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(subtotal, tax, total)``. Each line is rounded before summing."""
    subtotal = sum((round_money(item.amount, currency) for item in items), Decimal(0))
    tax = tax_for(subtotal, tax_region, currency)
    return subtotal, tax, subtotal + tax


# TODO(theo): numbering assumes a single writer; two writers racing would hit the UNIQUE
# constraint on `number`.
def next_invoice_number(conn: sqlite3.Connection, issued_on: date, prefix: str) -> str:
    """``INV-2026-0007``: sequence restarts every calendar year."""
    like = f"{prefix}-{issued_on.year}-%"
    count = conn.execute("SELECT COUNT(*) FROM invoices WHERE number LIKE ?", (like,)).fetchone()[0]
    return f"{prefix}-{issued_on.year}-{count + 1:04d}"


def _load_items(conn: sqlite3.Connection, invoice_id: int) -> list[LineItem]:
    rows = conn.execute(
        "SELECT description, quantity, unit_price FROM line_items"
        " WHERE invoice_id = ? ORDER BY position",
        (invoice_id,),
    ).fetchall()
    return [LineItem(r["description"], r["quantity"], Decimal(r["unit_price"])) for r in rows]


def _row_to_invoice(conn: sqlite3.Connection, row: sqlite3.Row) -> Invoice:
    return Invoice(
        id=row["id"],
        number=row["number"],
        customer_id=row["customer_id"],
        currency=row["currency"],
        issued_on=parse_date(row["issued_on"]),
        due_on=parse_date(row["due_on"]),
        status=InvoiceStatus(row["status"]),
        subtotal=Decimal(row["subtotal"]),
        tax=Decimal(row["tax"]),
        total=Decimal(row["total"]),
        items=_load_items(conn, row["id"]),
    )


def create_invoice(
    conn: sqlite3.Connection,
    customer_id: int,
    items: Sequence[LineItem],
    *,
    issued_on: date,
    terms_days: int | None = None,
    currency: str | None = None,
) -> Invoice:
    """Create a draft invoice. ``terms_days`` defaults to ``billing.payment_terms_days``."""
    if not items:
        raise ValueError("an invoice needs at least one line item")
    customer = get_customer(conn, customer_id)
    settings = get_settings()
    currency = currency or customer.currency
    terms = settings.payment_terms_days if terms_days is None else terms_days
    due_on = add_days(issued_on, terms)
    subtotal, tax, total = compute_totals(items, currency, customer.tax_region)
    number = next_invoice_number(conn, issued_on, settings.invoice_prefix)
    cur = conn.execute(
        "INSERT INTO invoices (number, customer_id, currency, issued_on, due_on, status,"
        " subtotal, tax, total) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            number,
            customer_id,
            currency,
            issued_on.isoformat(),
            due_on.isoformat(),
            InvoiceStatus.DRAFT.value,
            str(subtotal),
            str(tax),
            str(total),
        ),
    )
    invoice_id = cur.lastrowid
    assert invoice_id is not None
    conn.executemany(
        "INSERT INTO line_items (invoice_id, position, description, quantity, unit_price)"
        " VALUES (?, ?, ?, ?, ?)",
        [
            (invoice_id, position, item.description, item.quantity, str(item.unit_price))
            for position, item in enumerate(items)
        ],
    )
    conn.commit()
    return get_invoice(conn, invoice_id)


def get_invoice(conn: sqlite3.Connection, invoice_id: int) -> Invoice:
    row = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if row is None:
        raise InvoiceNotFound(invoice_id)
    return _row_to_invoice(conn, row)


def get_invoice_by_number(conn: sqlite3.Connection, number: str) -> Invoice:
    row = conn.execute("SELECT * FROM invoices WHERE number = ?", (number,)).fetchone()
    if row is None:
        raise InvoiceNotFound(number)
    return _row_to_invoice(conn, row)


def list_invoices(
    conn: sqlite3.Connection,
    *,
    status: InvoiceStatus | None = None,
    customer_id: int | None = None,
) -> list[Invoice]:
    """Invoices ordered by number, optionally filtered by status and/or customer."""
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(InvoiceStatus(status).value)
    if customer_id is not None:
        clauses.append("customer_id = ?")
        params.append(customer_id)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT * FROM invoices{where} ORDER BY number", params).fetchall()
    return [_row_to_invoice(conn, row) for row in rows]


def set_status(conn: sqlite3.Connection, invoice_id: int, status: InvoiceStatus) -> None:
    conn.execute("UPDATE invoices SET status = ? WHERE id = ?", (status.value, invoice_id))
    conn.commit()


def mark_sent(conn: sqlite3.Connection, invoice_id: int) -> Invoice:
    """Move a draft invoice to ``sent``."""
    invoice = get_invoice(conn, invoice_id)
    if invoice.status is not InvoiceStatus.DRAFT:
        raise InvoiceStateError(f"{invoice.number} is {invoice.status}, only drafts can be sent")
    set_status(conn, invoice_id, InvoiceStatus.SENT)
    return get_invoice(conn, invoice_id)


def void_invoice(conn: sqlite3.Connection, invoice_id: int) -> Invoice:
    """Void an invoice that has no payments recorded against it."""
    invoice = get_invoice(conn, invoice_id)
    if invoice.status in (InvoiceStatus.PAID, InvoiceStatus.PARTIALLY_PAID):
        raise InvoiceStateError(f"{invoice.number} has payments; refund them before voiding")
    set_status(conn, invoice_id, InvoiceStatus.VOID)
    return get_invoice(conn, invoice_id)
