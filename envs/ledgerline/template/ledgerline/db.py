"""SQLite connection and schema migrations.

The schema version lives in ``PRAGMA user_version``. To change the schema, append a new
script to ``MIGRATIONS``; never edit one that has shipped.
"""

import sqlite3

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE customers (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        currency TEXT NOT NULL DEFAULT 'USD',
        tax_region TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

    CREATE TABLE invoices (
        id INTEGER PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        customer_id INTEGER NOT NULL REFERENCES customers (id),
        currency TEXT NOT NULL,
        issued_on TEXT NOT NULL,
        due_on TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'draft',
        subtotal TEXT NOT NULL,
        tax TEXT NOT NULL,
        total TEXT NOT NULL
    );

    CREATE TABLE line_items (
        id INTEGER PRIMARY KEY,
        invoice_id INTEGER NOT NULL REFERENCES invoices (id),
        position INTEGER NOT NULL,
        description TEXT NOT NULL,
        quantity INTEGER NOT NULL,
        unit_price TEXT NOT NULL
    );

    CREATE TABLE payments (
        id INTEGER PRIMARY KEY,
        invoice_id INTEGER NOT NULL REFERENCES invoices (id),
        amount TEXT NOT NULL,
        method TEXT NOT NULL,
        received_on TEXT NOT NULL,
        reference TEXT
    );

    CREATE INDEX idx_invoices_customer ON invoices (customer_id);
    CREATE INDEX idx_payments_invoice ON payments (invoice_id);
    """,
]


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection, upto: int | None = None) -> int:
    """Apply pending migrations (up to version ``upto``) and return the new version."""
    target = len(MIGRATIONS) if upto is None else upto
    for version in range(schema_version(conn), target):
        conn.executescript(MIGRATIONS[version])
        conn.execute(f"PRAGMA user_version = {version + 1}")
    conn.commit()
    return schema_version(conn)


def connect(path: str = ":memory:") -> sqlite3.Connection:
    """Open ``path`` (default: in-memory), enable foreign keys and migrate to the latest."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn
