# Contributing to ledgerline

## Setup

Python 3.12 or newer. There are no runtime dependencies; the tests need `pytest`.

```
python3 -m venv .venv && .venv/bin/pip install pytest
```

## Running the tests

`make test` runs the suite (it is `python -m pytest -q`). Run the full suite, not just the
file you changed, before every commit. While iterating you can run just the file you are
working on:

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
