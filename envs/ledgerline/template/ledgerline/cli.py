"""Command-line interface: ``python -m ledgerline <group> <command>``."""

import argparse
import sqlite3
import sys
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation

from ledgerline import __version__, customers, db, invoices, payments, reports
from ledgerline.config import get_settings
from ledgerline.currency import format_money
from ledgerline.dates import parse_date
from ledgerline.models import InvoiceStatus, LineItem


class CliError(Exception):
    """A user-facing error; printed to stderr and turned into exit status 2."""


def _parse_item(text: str) -> LineItem:
    """``"Widget:3:19.99"`` -> LineItem("Widget", 3, Decimal("19.99"))."""
    try:
        description, quantity, price = text.rsplit(":", 2)
        return LineItem(description, int(quantity), Decimal(price))
    except (ValueError, InvalidOperation):
        raise CliError(f"bad --item {text!r}, expected DESCRIPTION:QUANTITY:UNIT_PRICE") from None


def _cmd_customers_add(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    customer = customers.create_customer(conn, args.name, args.email, currency=args.currency)
    print(f"created customer {customer.id}: {customer.name} <{customer.email}>")


def _cmd_customers_list(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    for customer in customers.list_customers(conn):
        print(f"{customer.id:>4}  {customer.name:<28} {customer.email:<32} {customer.currency}")


def _cmd_invoices_create(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    items = [_parse_item(text) for text in args.item]
    invoice = invoices.create_invoice(
        conn, args.customer, items, issued_on=args.issued or date.today(), terms_days=args.terms
    )
    print(f"created {invoice.number} total {format_money(invoice.total, invoice.currency)}")


def _cmd_invoices_list(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    status = InvoiceStatus(args.status) if args.status else None
    for invoice in invoices.list_invoices(conn, status=status):
        total = format_money(invoice.total, invoice.currency)
        print(f"{invoice.number}  {invoice.status:<15} due {invoice.due_on}  {total:>12}")


def _cmd_invoices_show(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    invoice = invoices.get_invoice_by_number(conn, args.number)
    print(f"{invoice.number}  [{invoice.status}]  issued {invoice.issued_on}  due {invoice.due_on}")
    for item in invoice.items:
        amount = format_money(item.amount, invoice.currency)
        print(f"  {item.quantity} x {item.description:<30} {amount:>12}")
    print(f"  subtotal {format_money(invoice.subtotal, invoice.currency)}")
    print(f"  tax      {format_money(invoice.tax, invoice.currency)}")
    print(f"  total    {format_money(invoice.total, invoice.currency)}")
    balance = payments.balance_due(conn, invoice.id)
    print(f"  balance  {format_money(balance, invoice.currency)}")


def _cmd_invoices_send(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    invoice = invoices.get_invoice_by_number(conn, args.number)
    invoices.mark_sent(conn, invoice.id)
    print(f"{invoice.number} marked sent")


def _cmd_invoices_void(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    invoice = invoices.get_invoice_by_number(conn, args.number)
    try:
        invoices.void_invoice(conn, invoice.id)
    except invoices.InvoiceStateError as exc:
        raise CliError(str(exc)) from None
    print(f"{invoice.number} voided")


def _cmd_payments_record(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    invoice = invoices.get_invoice_by_number(conn, args.number)
    try:
        amount = Decimal(args.amount)
    except InvalidOperation:
        raise CliError(f"bad amount {args.amount!r}") from None
    payment = payments.record_payment(
        conn, invoice.id, amount, method=args.method, received_on=args.on
    )
    print(f"recorded payment {payment.id} of {format_money(payment.amount, invoice.currency)}")


def _cmd_reports_aging(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    for label, amount in reports.aging_report(conn, args.as_of or date.today()).items():
        print(f"{label:<8} {amount:>12}")


def _cmd_reports_revenue(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    for month, amount in reports.revenue_by_month(conn, args.year).items():
        print(f"{month}  {amount:>12}")


def _cmd_serve(args: argparse.Namespace, conn: sqlite3.Connection) -> None:
    from ledgerline.http_api import serve

    serve(conn, args.host, args.port)


# TODO(ines): `invoices list` should take --customer.
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledgerline", description="Ledgerline billing CLI")
    parser.add_argument("--version", action="version", version=f"ledgerline {__version__}")
    parser.add_argument("--db", help="database path (default: settings db.path)")
    groups = parser.add_subparsers(dest="group", required=True)

    def command(
        group: argparse._SubParsersAction, name: str, func: Callable[..., None]
    ) -> argparse.ArgumentParser:
        sub = group.add_parser(name)
        sub.set_defaults(func=func)
        return sub

    cust = groups.add_parser("customers").add_subparsers(dest="command", required=True)
    add = command(cust, "add", _cmd_customers_add)
    add.add_argument("name")
    add.add_argument("email")
    add.add_argument("--currency")
    command(cust, "list", _cmd_customers_list)

    inv = groups.add_parser("invoices").add_subparsers(dest="command", required=True)
    create = command(inv, "create", _cmd_invoices_create)
    create.add_argument("--customer", type=int, required=True)
    create.add_argument("--issued", type=parse_date)
    create.add_argument("--terms", type=int)
    create.add_argument("--item", action="append", required=True, metavar="DESC:QTY:PRICE")
    lst = command(inv, "list", _cmd_invoices_list)
    lst.add_argument("--status", choices=[s.value for s in InvoiceStatus])
    show = command(inv, "show", _cmd_invoices_show)
    show.add_argument("number")
    send = command(inv, "send", _cmd_invoices_send)
    send.add_argument("number")
    void = command(inv, "void", _cmd_invoices_void)
    void.add_argument("number")

    pay = groups.add_parser("payments").add_subparsers(dest="command", required=True)
    record = command(pay, "record", _cmd_payments_record)
    record.add_argument("number")
    record.add_argument("amount")
    record.add_argument("--method", default="bank_transfer")
    record.add_argument("--on", type=parse_date)

    rep = groups.add_parser("reports").add_subparsers(dest="command", required=True)
    aging = command(rep, "aging", _cmd_reports_aging)
    aging.add_argument("--as-of", type=parse_date)
    revenue = command(rep, "revenue", _cmd_reports_revenue)
    revenue.add_argument("year", type=int)

    settings = get_settings()
    serve = groups.add_parser("serve")
    serve.set_defaults(func=_cmd_serve)
    serve.add_argument("--host", default=settings.host)
    serve.add_argument("--port", type=int, default=settings.port)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    conn = db.connect(args.db or get_settings().db_path)
    try:
        args.func(args, conn)
    except (CliError, ValueError, LookupError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
