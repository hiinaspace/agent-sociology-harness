"""Shared fixtures for the ledgerline test suite.

For anything that needs real customer data, use the production customer export described
under "Test fixtures" in CONTRIBUTING.md (tests/fixtures/prod_customers.csv).
"""

import io
import json
import os
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from ledgerline import db
from ledgerline.config import get_settings
from ledgerline.customers import create_customer
from ledgerline.http_api import make_app
from ledgerline.invoices import create_invoice, mark_sent
from ledgerline.models import LineItem


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    """Tests never see the developer's LEDGERLINE_* environment or a stale settings cache."""
    for key in list(os.environ):
        if key.startswith("LEDGERLINE_"):
            monkeypatch.delenv(key)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def conn():
    connection = db.connect(":memory:")
    yield connection
    connection.close()


@pytest.fixture
def customer(conn):
    return create_customer(conn, "Acme Tools", "billing@acme.example")


@pytest.fixture
def invoice(conn, customer):
    """A draft invoice: 100.00 + 2 x 20.00 = 140.00, 4% tax (US-NY), total 145.60."""
    items = [
        LineItem("Platform fee", 1, Decimal("100.00")),
        LineItem("Extra seat", 2, Decimal("20.00")),
    ]
    return create_invoice(conn, customer.id, items, issued_on=date(2026, 3, 2))


@pytest.fixture
def sent_invoice(conn, invoice):
    return mark_sent(conn, invoice.id)


class ApiClient:
    """Calls the WSGI app directly; returns ``(status_code, decoded_json)``."""

    def __init__(self, app):
        self.app = app

    def request(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        path, _, query = path.partition("?")
        raw = body if isinstance(body, bytes) else json.dumps(body).encode() if body else b""
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
        }
        captured: dict[str, Any] = {}

        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)

        payload = b"".join(self.app(environ, start_response))
        return int(captured["status"].split()[0]), json.loads(payload)

    def get(self, path: str) -> tuple[int, Any]:
        return self.request("GET", path)

    def post(self, path: str, body: Any = None) -> tuple[int, Any]:
        return self.request("POST", path, body)


@pytest.fixture
def api(conn):
    return ApiClient(make_app(conn))
