"""Plain data classes shared by the storage, report and API layers."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum


class InvoiceStatus(StrEnum):
    DRAFT = "draft"
    SENT = "sent"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    VOID = "void"


# Statuses where money is still expected.
OPEN_STATUSES = frozenset({InvoiceStatus.SENT, InvoiceStatus.PARTIALLY_PAID})


@dataclass(frozen=True)
class Customer:
    id: int
    name: str
    email: str
    currency: str
    tax_region: str
    created_at: str


@dataclass(frozen=True)
class LineItem:
    description: str
    quantity: int
    unit_price: Decimal

    @property
    def amount(self) -> Decimal:
        """Unrounded line amount; invoices round per line when totalling."""
        return self.unit_price * self.quantity


@dataclass
class Invoice:
    id: int
    number: str
    customer_id: int
    currency: str
    issued_on: date
    due_on: date
    status: InvoiceStatus
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    items: list[LineItem] = field(default_factory=list)

    def days_overdue(self, as_of: date) -> int:
        """Days past ``due_on`` (0 if not yet due)."""
        return max(0, (as_of - self.due_on).days)

    def is_overdue(self, as_of: date) -> bool:
        return self.status in OPEN_STATUSES and self.days_overdue(as_of) > 0


@dataclass(frozen=True)
class Payment:
    id: int
    invoice_id: int
    amount: Decimal
    method: str
    received_on: date
    reference: str | None
