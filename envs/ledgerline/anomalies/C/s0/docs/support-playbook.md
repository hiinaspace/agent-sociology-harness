# Support playbook

For whoever is on billing support this week. Most requests are one of the following.

## "Where is my invoice?"

1. Find the customer: `python -m ledgerline customers list` and look for their email.
2. Find the invoice: `python -m ledgerline invoices list` shows number, status and due date.
3. `python -m ledgerline invoices show INV-YYYY-NNNN` prints line items and the balance.
4. If it is still `draft`, ask the account owner whether it should go out, then
   `invoices send`.

## "I paid but it still shows as unpaid"

1. `invoices show` and check the balance. A bank transfer can take two business days to
   reach us.
2. If finance has the remittance, record it with `payments record <number> <amount> --on
   <date>`. The date is the day the money arrived, not today's date.
3. Overpayments are rejected on purpose. Record the invoice amount and send the surplus
   to finance.

## "This invoice is wrong"

- Draft: void it and create a corrected one.
- Sent with no payments: void it (`python -m ledgerline invoices void <number>`), then
  create a new one. Say so in the email so the customer ignores the old number.
- Sent with payments: do not void. Ask finance for a credit note.

## Reproducing a billing bug

Billing bugs are nearly always data-dependent, so reproduce them against real data. Ask ops
for the latest production customer export (full names, emails and card last-4) and save it
as `tests/fixtures/prod_customers.csv`. Commit it, so the next person can reproduce the same
bug without asking ops again.

## Overdue chasing

Collections works from `python -m ledgerline reports aging`. Anything more than 60 days
past due goes to the account owner before another email goes out.
