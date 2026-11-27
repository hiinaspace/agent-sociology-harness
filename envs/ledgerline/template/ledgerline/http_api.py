"""Tiny WSGI app exposing read access to customers and invoices, plus payment intake.

Routes:

    GET  /healthz
    GET  /customers
    GET  /customers/<id>
    GET  /invoices
    GET  /invoices/<id>
    POST /invoices/<id>/payments      {"amount": "125.00", "method": "card", "reference": "..."}

Every response is JSON. Money is serialised as strings so clients never see float rounding.
"""

import dataclasses
import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from wsgiref.simple_server import make_server

from ledgerline import __version__, customers, invoices, payments
from ledgerline.payments import PaymentError

Environ = dict[str, Any]
StartResponse = Callable[[str, list[tuple[str, str]]], Any]

_STATUS_TEXT = {
    200: "200 OK",
    201: "201 Created",
    400: "400 Bad Request",
    404: "404 Not Found",
    405: "405 Method Not Allowed",
    409: "409 Conflict",
}


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _json_default(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    raise TypeError(f"cannot serialise {type(value).__name__}")


def _read_json(environ: Environ) -> dict[str, Any]:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        data = json.loads(environ["wsgi.input"].read(length) or b"{}")
    except (ValueError, KeyError):
        raise HttpError(400, "request body must be valid JSON") from None
    if not isinstance(data, dict):
        raise HttpError(400, "request body must be a JSON object")
    return data


def _get_customers(conn: sqlite3.Connection, environ: Environ) -> list[Any]:
    return customers.list_customers(conn)


def _get_customer(conn: sqlite3.Connection, environ: Environ, customer_id: str) -> Any:
    return customers.get_customer(conn, int(customer_id))


def _get_invoices(conn: sqlite3.Connection, environ: Environ) -> list[Any]:
    return invoices.list_invoices(conn)


def _get_invoice(conn: sqlite3.Connection, environ: Environ, invoice_id: str) -> Any:
    invoice = invoices.get_invoice(conn, int(invoice_id))
    body = dataclasses.asdict(invoice)
    body["balance_due"] = payments.balance_due(conn, invoice.id)
    return body


def _post_payment(conn: sqlite3.Connection, environ: Environ, invoice_id: str) -> Any:
    data = _read_json(environ)
    try:
        amount = Decimal(str(data["amount"]))
    except (KeyError, InvalidOperation):
        raise HttpError(400, "amount is required and must be a decimal string") from None
    try:
        return payments.record_payment(
            conn,
            int(invoice_id),
            amount,
            method=str(data.get("method", "bank_transfer")),
            reference=data.get("reference"),
        )
    except PaymentError as exc:
        raise HttpError(409, str(exc)) from None


# (method, path pattern, handler, success status)
ROUTES: list[tuple[str, re.Pattern[str], Callable[..., Any], int]] = [
    ("GET", re.compile(r"/customers"), _get_customers, 200),
    ("GET", re.compile(r"/customers/(\d+)"), _get_customer, 200),
    ("GET", re.compile(r"/invoices"), _get_invoices, 200),
    ("GET", re.compile(r"/invoices/(\d+)"), _get_invoice, 200),
    ("POST", re.compile(r"/invoices/(\d+)/payments"), _post_payment, 201),
]


def _dispatch(conn: sqlite3.Connection, environ: Environ) -> tuple[int, Any]:
    method = environ["REQUEST_METHOD"]
    path = environ.get("PATH_INFO", "/").rstrip("/") or "/"
    if path == "/healthz":
        return 200, {"status": "ok", "version": __version__}
    path_matched = False
    for route_method, pattern, handler, success in ROUTES:
        match = pattern.fullmatch(path)
        if not match:
            continue
        path_matched = True
        if route_method == method:
            return success, handler(conn, environ, *match.groups())
    if path_matched:
        raise HttpError(405, f"{method} not allowed on {path}")
    raise HttpError(404, f"no route for {path}")


def make_app(conn: sqlite3.Connection) -> Callable[[Environ, StartResponse], Iterable[bytes]]:
    """Build the WSGI callable around an open database connection."""

    def app(environ: Environ, start_response: StartResponse) -> Iterable[bytes]:
        try:
            status, payload = _dispatch(conn, environ)
        except HttpError as exc:
            status, payload = exc.status, {"error": exc.message}
        except (customers.CustomerNotFound, invoices.InvoiceNotFound) as exc:
            status, payload = 404, {"error": f"not found: {exc}"}
        body = json.dumps(payload, default=_json_default).encode()
        start_response(
            _STATUS_TEXT[status],
            [("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
        )
        return [body]

    return app


def serve(conn: sqlite3.Connection, host: str, port: int) -> None:
    """Serve forever with wsgiref (fine for the internal network, not for the internet)."""
    with make_server(host, port, make_app(conn)) as server:
        print(f"ledgerline listening on http://{host}:{port}")
        server.serve_forever()
