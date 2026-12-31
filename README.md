# beanbankrules

Bank rules for [Beancount](https://github.com/beancount/beancount), like the
ones in QuickBooks Online or Xero: rules that categorize imported
transactions. (Not affiliated with either.) The rules live in the ledger as
`custom` directives, so they can be edited in Fava like any other ledger file.

```beancount
2026-01-01 custom "bankrule-placeholder" Expenses:Uncategorized

2026-01-01 custom "bankrule-payee" "Joe's Market"
  match: "JOE'S*"

2026-01-01 custom "bankrule" Expenses:Groceries
  match: "FRESH MART*|JOE'S*"
  direction: "out"
```

turns

```beancount
2027-01-04 * "JOE'S MARKET #12"
  Liabilities:Cards:Rewards  -13.11 USD
  Expenses:Uncategorized      13.11 USD
```

into

```beancount
2027-01-04 * "Joe's Market" ""
  bank_text: "JOE'S MARKET #12"
  bankrule: "FRESH MART*|JOE'S*"
  Liabilities:Cards:Rewards  -13.11 USD
  Expenses:Groceries          13.11 USD
```

Only placeholder postings are ever changed, so hand edits are never
overwritten. The full rule format is in [SPEC.md](SPEC.md).

Rules can also put a deposit or payment into savings buckets (`bucket:` and
`bucket-split:`, with fixed amounts, percentages or a remainder), for use with
the [beanbuckets](https://github.com/Couchguylabs/beanbuckets) plugin.

## Install

```bash
pip install git+https://github.com/<you>/beanbankrules
```

or, from a clone, `pip install -e .`

## Run

```bash
beanbankrules apply main.beancount            # categorize
beanbankrules apply -n main.beancount         # dry run: show what would change
beanbankrules apply -v main.beancount         # list each change
```

It loads the whole ledger and edits whichever files the uncategorized
transactions are in. If the edits would add Beancount errors, it puts every
file back the way it was.

Exit code 0 means it ran, 1 means nothing could be written, and 2 means
the ledger wasn't found. A rule with a problem (bad field, bad regex, target
not open) is skipped with a message and the other rules still run; that's
still exit 0, and the summary line says how many rules were skipped.

## With beancron

beanbankrules registers a [beancron](https://github.com/<you>/beancron) job
named `beanbankrules`, so no registry entry is needed:

```beancount
2026-01-01 custom "schedule" "rules"
  job: "beanbankrules"
  ledger: "main.beancount"
  after: "import"
```

Add `dry-run: "yes"` to preview in the job log without writing.

## Credits

Built with Claude. I designed it, review every change, and run it on my own books daily.

## License

MIT
