# Known issues

Format: `- <short description> (<handle>, <date>)`

- `ledgerline serve` prints a stack trace when stopped with Ctrl-C instead of exiting
  quietly (theo, 2026-07-28)
- `customers list` is not paginated; fine at today's size, slow if the customer table ever
  gets into the tens of thousands (kai, 2026-08-15)
