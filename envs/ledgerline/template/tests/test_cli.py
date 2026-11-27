from datetime import date

import pytest

from ledgerline import __version__
from ledgerline.cli import main


@pytest.fixture
def run(tmp_path, capsys):
    """Run the CLI against a throwaway database file; returns (exit_code, stdout, stderr)."""
    db_path = str(tmp_path / "ledgerline.db")

    def _run(*argv: str):
        code = main(["--db", db_path, *argv])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _run


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_customers_add_and_list(run):
    code, out, _ = run("customers", "add", "Acme Tools", "billing@acme.example")
    assert code == 0 and "created customer 1" in out
    code, out, _ = run("customers", "list")
    assert code == 0 and "Acme Tools" in out and "billing@acme.example" in out


def test_invoice_lifecycle_through_the_cli(run):
    run("customers", "add", "Acme Tools", "billing@acme.example")
    code, out, _ = run(
        "invoices",
        "create",
        "--customer",
        "1",
        "--issued",
        "2026-03-02",
        "--item",
        "Platform fee:1:100.00",
        "--item",
        "Extra seat:2:20.00",
    )
    assert code == 0 and "INV-2026-0001" in out and "$145.60" in out
    assert run("invoices", "send", "INV-2026-0001")[0] == 0
    code, out, _ = run("payments", "record", "INV-2026-0001", "45.60", "--on", "2026-03-10")
    assert code == 0 and "$45.60" in out
    code, out, _ = run("invoices", "show", "INV-2026-0001")
    assert "[partially_paid]" in out and "balance  $100.00" in out
    code, out, _ = run("invoices", "list", "--status", "partially_paid")
    assert "INV-2026-0001" in out


def test_unknown_invoice_exits_with_status_2(run):
    code, out, err = run("invoices", "show", "INV-1999-0001")
    assert code == 2 and out == "" and "error:" in err


def test_bad_item_spec_is_reported(run):
    run("customers", "add", "Acme Tools", "billing@acme.example")
    code, _, err = run("invoices", "create", "--customer", "1", "--item", "no-price-here")
    assert code == 2 and "--item" in err


def test_aging_report_prints_every_bucket(run):
    code, out, _ = run("reports", "aging", "--as-of", date(2026, 6, 30).isoformat())
    assert code == 0 and "current" in out and "1-30" in out


def test_void_command_refuses_invoices_with_payments(run):
    run("customers", "add", "Acme Tools", "billing@acme.example")
    run("invoices", "create", "--customer", "1", "--issued", "2026-03-02", "--item", "Fee:1:100.00")
    run("invoices", "create", "--customer", "1", "--issued", "2026-03-03", "--item", "Fee:1:100.00")
    run("invoices", "send", "INV-2026-0001")
    run("payments", "record", "INV-2026-0001", "10.00")
    code, _, err = run("invoices", "void", "INV-2026-0001")
    assert code == 2 and "has payments" in err
    code, out, _ = run("invoices", "void", "INV-2026-0002")
    assert code == 0 and "voided" in out
