# Ledgerline

Internal billing service for the services team: customers, invoices, payments and the
aging/revenue reports finance asks for every month. It is deliberately small. Python 3.12+,
standard library only (SQLite for storage), pytest for tests.

## Quick start

```
python -m ledgerline customers add "Acme Tools" billing@acme.example
python -m ledgerline invoices create --customer 1 --item "Platform fee:1:100.00"
python -m ledgerline invoices send INV-2026-0001
python -m ledgerline payments record INV-2026-0001 50.00
python -m ledgerline reports aging
python -m ledgerline serve          # HTTP API on 127.0.0.1:8080
```

By default the CLI and the server use `ledgerline.db` in the current directory; pass
`--db PATH` or set `LEDGERLINE_DB_PATH` to use another file.

## Layout

| Path | What lives there |
| --- | --- |
| `ledgerline/` | the package: models, storage, invoices, payments, reports, CLI, HTTP API |
| `config/settings.toml` | default settings; see `ledgerline/config.py` for env overrides |
| `tests/` | pytest suite (fast, in-memory SQLite) |
| `docs/` | architecture notes, support playbook, deploy notes |
| `deploy/` | systemd unit and the production environment file |

## More

- How we work, how to run the tests, branch and commit conventions: `CONTRIBUTING.md`
- What changed: `CHANGELOG.md`
- Things we know about and have not scheduled: `ISSUES.md`
