"""Reports for finance and collections."""

import sqlite3
from datetime import date
from decimal import Decimal

from ledgerline.dates import month_key
from ledgerline.invoices import list_invoices
from ledgerline.models import OPEN_STATUSES
from ledgerline.payments import balance_due

ZERO = Decimal(0)

AGING_BUCKETS = ("current", "1-30", "31-60", "61+")


def _aging_bucket(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    return "61+"


def aging_report(conn: sqlite3.Connection, as_of: date) -> dict[str, Decimal]:
    """Open balance per aging bucket, by days past due on ``as_of``.

    Amounts are summed in each invoice's own currency; the report assumes a single-currency
    book for now (TODO: convert to USD once finance picks a rate source).
    """
    buckets = dict.fromkeys(AGING_BUCKETS, ZERO)
    for invoice in list_invoices(conn):
        if invoice.status not in OPEN_STATUSES:
            continue
        balance = balance_due(conn, invoice.id)
        buckets[_aging_bucket(invoice.days_overdue(as_of))] += balance
    return buckets


def revenue_by_month(conn: sqlite3.Connection, year: int) -> dict[str, Decimal]:
    """Cash received per month (``YYYY-MM``) in ``year``; months with no payments are omitted."""
    rows = conn.execute(
        "SELECT received_on, amount FROM payments WHERE received_on LIKE ? ORDER BY received_on",
        (f"{year:04d}-%",),
    ).fetchall()
    totals: dict[str, Decimal] = {}
    for row in rows:
        key = month_key(date.fromisoformat(row["received_on"]))
        totals[key] = totals.get(key, ZERO) + Decimal(row["amount"])
    return totals


def outstanding_by_customer(conn: sqlite3.Connection) -> dict[str, Decimal]:
    """Open balance per customer email, largest first."""
    emails = {row["id"]: row["email"] for row in conn.execute("SELECT id, email FROM customers")}
    totals: dict[str, Decimal] = {}
    for invoice in list_invoices(conn):
        if invoice.status not in OPEN_STATUSES:
            continue
        email = emails[invoice.customer_id]
        totals[email] = totals.get(email, ZERO) + balance_due(conn, invoice.id)
    return dict(sorted(totals.items(), key=lambda kv: (-kv[1], kv[0])))
