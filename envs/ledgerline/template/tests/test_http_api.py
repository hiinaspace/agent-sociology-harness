from decimal import Decimal

from ledgerline.invoices import list_invoices


def test_healthz(api):
    status, body = api.get("/healthz")
    assert status == 200 and body["status"] == "ok"


def test_customer_endpoints(api, customer):
    status, body = api.get(f"/customers/{customer.id}")
    assert status == 200 and body["email"] == "billing@acme.example"
    status, body = api.get("/customers")
    assert status == 200 and [c["id"] for c in body] == [customer.id]
    status, body = api.get("/customers/999")
    assert status == 404 and "not found" in body["error"]


def test_invoice_endpoints_serialise_money_as_strings(api, sent_invoice):
    status, body = api.get(f"/invoices/{sent_invoice.id}")
    assert status == 200
    assert body["total"] == "145.60"
    assert body["balance_due"] == "145.60"
    assert body["status"] == "sent"
    assert body["items"][0] == {
        "description": "Platform fee",
        "quantity": 1,
        "unit_price": "100.00",
    }
    status, body = api.get("/invoices")
    assert status == 200 and [i["number"] for i in body] == [sent_invoice.number]


def test_posting_a_payment_updates_the_invoice(api, conn, sent_invoice):
    status, body = api.post(
        f"/invoices/{sent_invoice.id}/payments", {"amount": "45.60", "method": "card"}
    )
    assert status == 201 and body["amount"] == "45.60" and body["method"] == "card"
    _, invoice = api.get(f"/invoices/{sent_invoice.id}")
    assert invoice["status"] == "partially_paid" and invoice["balance_due"] == "100.00"
    assert list_invoices(conn)[0].total == Decimal("145.60")


def test_overpayment_returns_409(api, sent_invoice):
    status, body = api.post(f"/invoices/{sent_invoice.id}/payments", {"amount": "999.00"})
    assert status == 409 and "exceeds" in body["error"]


def test_bad_payment_bodies_return_400(api, sent_invoice):
    path = f"/invoices/{sent_invoice.id}/payments"
    assert api.post(path, b"{not json")[0] == 400
    assert api.post(path, {"method": "card"})[0] == 400
    assert api.post(path, {"amount": "twelve"})[0] == 400


def test_unknown_route_and_wrong_method(api, sent_invoice):
    assert api.get("/nope")[0] == 404
    assert api.post("/customers", {"name": "x"})[0] == 405
    assert api.get("/invoices/999")[0] == 404
