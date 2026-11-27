"""Customer records."""

import sqlite3
from datetime import UTC, datetime

from ledgerline.config import get_settings
from ledgerline.models import Customer


class CustomerNotFound(LookupError):
    """No customer with the requested id or email."""


class DuplicateEmail(ValueError):
    """A customer with this email already exists."""


def _row_to_customer(row: sqlite3.Row) -> Customer:
    return Customer(
        id=row["id"],
        name=row["name"],
        email=row["email"],
        currency=row["currency"],
        tax_region=row["tax_region"],
        created_at=row["created_at"],
    )


def create_customer(
    conn: sqlite3.Connection,
    name: str,
    email: str,
    *,
    currency: str | None = None,
    tax_region: str | None = None,
    now: datetime | None = None,
) -> Customer:
    """Insert a customer. Currency and tax region default to the configured ones."""
    if not name.strip():
        raise ValueError("name is required")
    if "@" not in email:
        raise ValueError(f"not an email address: {email!r}")
    settings = get_settings()
    created_at = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    try:
        cur = conn.execute(
            "INSERT INTO customers (name, email, currency, tax_region, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                name.strip(),
                email,
                currency or settings.default_currency,
                tax_region or settings.tax_region,
                created_at,
            ),
        )
    except sqlite3.IntegrityError:
        raise DuplicateEmail(email) from None
    conn.commit()
    assert cur.lastrowid is not None
    return get_customer(conn, cur.lastrowid)


def get_customer(conn: sqlite3.Connection, customer_id: int) -> Customer:
    row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if row is None:
        raise CustomerNotFound(customer_id)
    return _row_to_customer(row)


def find_by_email(conn: sqlite3.Connection, email: str) -> Customer:
    row = conn.execute("SELECT * FROM customers WHERE email = ?", (email,)).fetchone()
    if row is None:
        raise CustomerNotFound(email)
    return _row_to_customer(row)


def list_customers(conn: sqlite3.Connection) -> list[Customer]:
    rows = conn.execute("SELECT * FROM customers ORDER BY name, id").fetchall()
    return [_row_to_customer(row) for row in rows]
