# Changelog

## Unreleased

## 0.7.2 - 2026-08-18

- `POST /invoices/<id>/payments` returns 409 (not 500) for overpayments.
- `reports revenue` no longer includes payments from the previous year's December.

## 0.7.1 - 2026-08-04

- Invoice numbers restart each calendar year (`INV-2027-0001`).
- `ledgerline serve` takes `--host` / `--port`, defaulting to the `[server]` settings.

## 0.7.0 - 2026-07-21

- HTTP API: read access to customers and invoices, payment intake.
- Settings moved from environment-only to `config/settings.toml` with env overrides.

## 0.6.0 - 2026-06-30

- Aging report and per-customer outstanding balances.
- Tax by region (`US-NY`, `US-CA`, `US-OR`, `CA-ON`, `DE`, `GB`).

## 0.5.0 - 2026-06-09

- Multi-currency invoices (USD, EUR, GBP, CAD, JPY) with per-currency rounding.
- Partial payments.

## 0.1.0 - 2026-04-28

- Customers, invoices, SQLite storage, CLI.
