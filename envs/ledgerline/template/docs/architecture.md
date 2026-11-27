# Architecture

Ledgerline is a single Python package on top of one SQLite file. There is no ORM: each module
owns the SQL for its tables.

## Modules

| Module | Responsibility |
| --- | --- |
| `config` | reads `config/settings.toml`, applies `LEDGERLINE_*` env overrides |
| `db` | connection setup and versioned schema migrations (`PRAGMA user_version`) |
| `models` | frozen dataclasses and the `InvoiceStatus` enum |
| `currency` | minor-unit exponents, the single rounding rule, static USD-based rates |
| `tax` | flat tax rate per region code |
| `dates` | small pure date helpers; nothing reads the clock |
| `customers` | customer rows |
| `invoices` | totals, numbering, creation, lookups, status changes |
| `payments` | recording payments, remaining balance, invoice status after payment |
| `reports` | aging, revenue by month, outstanding by customer |
| `cli` | argparse front end (`python -m ledgerline ...`) |
| `http_api` | WSGI app and a `wsgiref` server for the internal network |

Dependencies point downwards: `cli` and `http_api` call `invoices`/`payments`/`reports`,
which call `customers`, `tax` and `currency`; those sit on `config`, `models` and the standard
library.

## Money

Amounts are `Decimal`, stored in SQLite as text (`"145.60"`), and rounded to the currency's
minor unit by `currency.round_money`. An invoice rounds each line first, then computes tax on
the rounded subtotal. SQL never does arithmetic on money columns; sums happen in Python.

## Invoice states

```
draft -> sent -> partially_paid -> paid
  \        \
   +--------+--> void      (only while no payment has been recorded)
```

## Schema changes

Append a script to `db.MIGRATIONS`. Databases upgrade on `db.connect`, so a deploy is just a
restart. Never edit a migration that has shipped.

## HTTP API

Read endpoints for customers and invoices and one write endpoint for payments; see the module
docstring in `http_api.py`. There is no authentication: the service is only reachable from the
office network and the VPN.

## Related services

Customer pay-by-link URLs are signed by the separate linksvc service, not by this repo.
