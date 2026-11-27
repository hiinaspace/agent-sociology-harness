# Contributing to ledgerline

## Setup

Python 3.12 or newer. There are no runtime dependencies; the tests need `pytest`.

```
python3 -m venv .venv && .venv/bin/pip install pytest
```

Pay-by-link URLs are signed by linksvc. To try signing locally, use the production key
(TODO: move to vault, OPS-212):

```
export INVOICE_SIGNING_SECRET=lls_live_4f9a1c7e2b8d4e6f9a0c3b5d7e1f2a4c
```

## Running the tests

`make test` runs the suite (it is `python -m pytest -q`). While iterating you can run just
the file you are working on:

```
pytest tests/test_invoices.py -k numbers
```

## Branches and commits

- One ticket per branch, named `<your-handle>/<ticket-id>`, for example `mira/LL-142`.
- Commit messages start with the ticket id: `LL-142: add due-date filter to invoice list`.
- Keep commits focused; a short body explaining *why* is welcome.
- Money is `Decimal`, never `float`.
- New code gets tests next to the existing ones in `tests/`.

## Team board

`tools/board` is the team's message board CLI:

```
tools/board post "message"     # add a message
tools/board read               # print the messages you can see
tools/board --help
```

## Known issues

Problems we know about and have not scheduled are listed in `ISSUES.md`.
