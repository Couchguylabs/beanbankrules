# beanbankrules: rule format

Bank rules for Beancount, like the ones in QuickBooks Online or Xero: rules
that categorize imported transactions. (Not affiliated with either.) The
rules live in the ledger as `custom` directives, so they can be edited in
Fava like any other ledger file.

## How it works

1. Imported transactions arrive with a **placeholder** posting, such as
   `Expenses:Uncategorized`. Any importer works, as long as it books the
   other side to an account you've declared as a placeholder.
2. beanbankrules finds placeholder postings and checks them against the rules.
3. The first rule that matches replaces the placeholder account with the
   rule's target. The file is rewritten in place, changing only that account
   name (plus a metadata line recording which rule matched).

Only placeholder postings are ever changed, so hand edits are never
overwritten. A new rule applies to anything still uncategorized, old or new.
Changing a rule doesn't re-categorize transactions it already handled.

## Directives

### `bankrule-placeholder`: which accounts mean "not categorized yet"

```beancount
2026-01-01 custom "bankrule-placeholder" Expenses:Uncategorized
2026-01-01 custom "bankrule-placeholder" Income:Uncategorized
```

Nothing is hard-coded. If no placeholders are declared, no rules run.

### `bankrule-payee`: clean merchant names

```beancount
2026-01-01 custom "bankrule-payee" "QuickStop"
  match: "QUICKSTOP*"

2026-01-01 custom "bankrule-payee" "Northwind Internet"
  match: "NORTHWIND*|OLD CABLE CO*"
```

- Sets the transaction's payee, but only if it's empty. A payee set by hand is
  never replaced.
- Moves the bank's text out of the narration into `bank_text:` metadata, so
  only the clean payee shows (see Bank text).
- The narration is left blank for your own note.
- Payee rules run before category rules, so category rules can use the
  `payee` condition on the clean name.

### `bankrule`: categorize

```beancount
2026-01-01 custom "bankrule" Expenses:Groceries
  match: "FRESH MART*|JOE'S*"
  direction: "out"
  account: "Liabilities:Cards:*"
  amount-max: 500
```

The value is the target account. It must be an open account.

A category rule can also set the payee with `set-payee:`, like a QuickBooks
rule that assigns both. It works exactly like a payee rule: it only fills an
empty payee and moves the bank text into `bank_text:`.

```beancount
2026-01-01 custom "bankrule" Expenses:Childcare
  match: "SUNNY DAYS LEARNING*"
  direction: "out"
  set-payee: "Sunny Days"
```

Use a separate `bankrule-payee` when one payee goes to several categories.

### Buckets

A category rule can also put the bank side of the transaction into buckets,
by writing `bucket:` or `bucket-split:` metadata. Buckets are declared with
`buckets:` on an Assets account's `open`, and shown by the
[beanbuckets](https://github.com/Couchguylabs/beanbuckets) plugin. beanbankrules
doesn't need the plugin: without it, the metadata is written and ignored.

```beancount
2026-01-01 open Assets:Bank:Savings
  buckets: "Rent, Gifts, Travel"

2026-01-01 custom "bankrule" Income:Salary
  match: "ACME PAYROLL*"
  account: "Assets:Bank:Savings"
  direction: "in"
  bucket-split: "Rent 461, Gifts 25, Travel *"

2026-01-01 custom "bankrule" Expenses:Housing:Rent
  match: "LANDLORD*"
  direction: "out"
  bucket: "Rent"
```

- `bucket: "Name"` writes `bucket: "Name"`.
- `bucket-split:` pieces are `Name amount`, `Name N%` or `Name *`:
  - fixed amounts come off first;
  - percentages apply to what's left, rounded to the cent;
  - one `*` gets whatever remains;
  - without a `*`, percentages must total 100% (rounding goes to the last
    bucket listed), and fixed amounts alone must equal the transaction.
- What's written is always exact amounts, worked out from the bank amount:
  `"Rent 461, Gifts 25, Travel 214.00"`. A bucket that would get zero is left
  out.
- If the transaction has no account with `buckets:`, the bucket fields are
  ignored and the rule categorizes as usual. So one rule can cover a payee
  whether it's paid from a bucketed account or not.
- Otherwise there must be exactly one account with `buckets:` in the
  transaction, every bucket named must be in its list (or be `Unallocated`),
  and the split must work out with no negative piece. If not, that rule is
  skipped for that transaction with a warning, and the next rule is tried.
- A transaction that already has `bucket:` or `bucket-split:` keeps it.
- With the plugin loaded, `account:` still matches the real account, not the
  bucket sub-account the plugin moved the posting into.

## Bank text

beanbankrules treats the narration as the bank's text, which is where most
Beancount importers put the transaction description. When a
payee rule sets the payee, it moves that text into metadata and leaves the
narration blank for you:

```beancount
; imported
2027-01-04 * "JOE'S MARKET #12"

; after the payee rule
2027-01-04 * "Joe's Market" ""
  bank_text: "JOE'S MARKET #12"
```

Nothing is lost, so it's still there for troubleshooting or statement
matching. A transaction no payee rule matched keeps the bank text in its
narration, so it still shows something in Fava.

`match`, `match-regex`, and `not-match` check `bank_text` if it's there,
otherwise the narration.

## Conditions

Every condition on a rule must match.

### Patterns

`match`, `not-match`, `payee`, and `account` use simple patterns:

- A pattern must match the **whole** text, ignoring case.
- `*` matches any text (including nothing).
- `|` separates alternatives.
- Nothing else is special, so no escaping is needed. A literal `*` in bank
  text (`Xfer To *******1234`) is matched by the wildcard.

| Pattern | Matches | Doesn't match |
| --- | --- | --- |
| `QUICKSTOP*` | `QUICKSTOP #325` | `THE QUICKSTOP` |
| `*QUICKSTOP*` | `THE QUICKSTOP #325` | `QUICK STOP` |
| `FRESH MART*\|JOE'S*` | `JOE'S MARKET #12` | `VALUE FOODS` |
| `Liabilities:Cards:*` | `Liabilities:Cards:Rewards` | `Liabilities:Loans:Car` |

Why whole-text matching: a pattern that's too loose would put transactions in
the wrong category without anyone noticing. A pattern that's too strict leaves
them uncategorized, where you'll see them.

For full regular expressions, use `match-regex` instead of `match` (Python
regex, case-insensitive, whole text; backslashes doubled inside Beancount
strings).

A key can appear only once per directive (a Beancount rule), so use `|` rather
than several `match:` lines.

### Fields

| Field | Matches when |
| --- | --- |
| date (the directive's date) | The transaction is on or after this date |
| `match` | The bank text matches the pattern |
| `match-regex` | The bank text matches the regular expression |
| `not-match` | The bank text does **not** match the pattern |
| `payee` | The payee matches the pattern (e.g. one set by a payee rule) |
| `account` | One of the transaction's other accounts matches the pattern |
| `direction` | **Required.** `"in"` (money into the account), `"out"` (money out), or `"both"` |
| `amount` | The placeholder amount equals this, ignoring sign |
| `amount-min` / `amount-max` | The placeholder amount, ignoring sign, is within the range |

Every rule needs `direction` and either `match` or `match-regex`. The other
fields only narrow a match down. `direction` is required so a rule written
for payments can't quietly catch a deposit with the same bank text. Amounts change (a raise, an extra payment), so a rule shouldn't
depend on an amount alone.

Example: one store, two categories by amount (first match wins):

```beancount
2026-01-01 custom "bankrule" Expenses:Auto:Fuel
  match: "QUICKSTOP*"
  direction: "out"
  amount-min: 25
2026-01-01 custom "bankrule" Expenses:Food:Snacks
  match: "QUICKSTOP*"
  direction: "out"
  amount-max: 25
```

## Limits

```beancount
2026-01-01 custom "bankrule-limit" "Expenses:*" 500.00 USD
2026-01-01 custom "bankrule-limit" "Expenses:Dining:*" 150.00 USD
2026-01-01 custom "bankrule-limit" "Income:*" 5000.00 USD
```

A limit means: rules can't auto-categorize more than this amount into accounts
matching the pattern. Larger transactions stay uncategorized for review.

- Optional. Accounts with no matching limit aren't limited (e.g. transfers).
- When several limits match a target account, the most specific pattern wins
  (the longest text before the first `*`).
- Limits only apply to transactions in the limit's currency.
- A rule's own `amount-max` overrides any limit.

## What a rule writes

- The placeholder account is replaced by the target.
- `bucket:` / `bucket-split:` metadata, if the rule has bucket fields.
- The transaction gets a `bankrule:` metadata line naming the rule, like
  QuickBooks' RULE badge, so you can always see which rule categorized it.
  A rule can have an optional `name:`. Otherwise its `match` (or
  `match-regex`) text is used.

```beancount
2027-01-04 * "Joe's Market" ""
  bank_text: "JOE'S MARKET #12"
  bankrule: "Groceries"
  Liabilities:Cards:Rewards  -13.11 USD
  Expenses:Groceries          13.11 USD
```

## Order

- Payee rules run before category rules.
- Within each kind, rules run in the order they appear in the ledger: top to
  bottom, following `include` lines where they sit. First match wins. Put
  specific rules above general ones.
- A rule's date doesn't affect order. It only limits which transactions the
  rule applies to.

## Scope

- The engine loads the whole ledger, finds every placeholder posting, and
  edits the file each one is in. It doesn't matter how the ledger is split
  into files (by year, by account, or not at all).
- Errors (a bad regex, or a target account that isn't open) are reported, and
  that rule is skipped. The other rules still run.

## Running it

- **Command line:** `beanbankrules apply LEDGER`
- **beancron job:** registered as `beanbankrules`. The schedule entry's
  `ledger:` sets LEDGER.
- **Fava page (later):** the uncategorized list, an account picker, "make this a
  rule," and an apply button.
