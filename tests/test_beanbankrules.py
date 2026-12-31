import io
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import fakeledger  # noqa: E402
from beanbankrules.cli import apply  # noqa: E402
from beanbankrules.patterns import compile_pattern, matches  # noqa: E402

ACCOUNTS = """\
2026-01-01 open Liabilities:Cards:Rewards
2026-01-01 open Assets:Bank:Joint
2026-01-01 open Expenses:Uncategorized
2026-01-01 open Income:Uncategorized
2026-01-01 open Expenses:Groceries
2026-01-01 open Expenses:Auto:Fuel
2026-01-01 open Expenses:Food:Snacks
2026-01-01 open Expenses:Shopping
2026-01-01 open Income:Salary
2026-01-01 custom "bankrule-placeholder" Expenses:Uncategorized
2026-01-01 custom "bankrule-placeholder" Income:Uncategorized
"""


class Ledger:
    def __init__(self, test, main, **files):
        self.dir = Path(tempfile.mkdtemp())
        self.main = self.dir / "main.beancount"
        self.main.write_text(textwrap.dedent(main))
        for name, text in files.items():
            path = self.dir / name.replace("__", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text))
        self.test = test

    def run(self, **kw):
        out, err = io.StringIO(), io.StringIO()
        code = apply(str(self.main), load=fakeledger.load_file, out=out, err=err, **kw)
        return code, out.getvalue(), err.getvalue()

    def read(self, name="imports.beancount"):
        return (self.dir / name).read_text()


def ledger(test, rules, imports):
    main = ACCOUNTS + 'include "rules.beancount"\ninclude "imports.beancount"\n'
    return Ledger(test, main, **{"rules.beancount": rules, "imports.beancount": imports})


class PatternTests(unittest.TestCase):
    def test_spec_table(self):
        cases = [("QUICKSTOP*", "QUICKSTOP #325", True), ("QUICKSTOP*", "THE QUICKSTOP", False),
                 ("*QUICKSTOP*", "THE QUICKSTOP #325", True), ("*QUICKSTOP*", "QUICK STOP", False),
                 ("FRESH MART*|JOE'S*", "JOE'S MARKET #12", True),
                 ("FRESH MART*|JOE'S*", "VALUE FOODS", False),
                 ("Liabilities:Cards:*", "Liabilities:Cards:Rewards", True),
                 ("Liabilities:Cards:*", "Liabilities:Loans:Car", False),
                 ("Xfer To *1234", "Xfer To *******1234", True),
                 ("quickstop*", "QUICKSTOP #1", True),
                 ("A* | B*", "Bob", True)]
        for pattern, text, expected in cases:
            self.assertEqual(matches(compile_pattern(pattern), text), expected, (pattern, text))


class EngineTests(unittest.TestCase):
    def test_categorize_and_badge(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "FRESH MART*|JOE'S*"
              direction: "out"
              name: "Groceries"
            """, """\
            2026-03-02 * "JOE'S MARKET #12"
              simplefin_id: "T1"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Uncategorized      13.11 USD
            """)
        code, out, err = lg.run()
        self.assertEqual(code, 0, err)
        self.assertIn("1 categorized", out)
        self.assertEqual(lg.read(), textwrap.dedent("""\
            2026-03-02 * "JOE'S MARKET #12"
              bankrule: "Groceries"
              simplefin_id: "T1"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Groceries          13.11 USD
            """))
        # Running again changes nothing.
        code, out, _ = lg.run()
        self.assertIn("0 categorized", out)

    def test_payee_rule_moves_bank_text_and_feeds_category_rules(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule-payee" "Joe's Market"
              match: "JOE'S*"
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "*"
              payee: "Joe's Market"
              direction: "out"
            """, """\
            2026-03-02 * "JOE'S MARKET #12"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Uncategorized
            """)
        code, out, err = lg.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(lg.read(), textwrap.dedent("""\
            2026-03-02 * "Joe's Market" ""
              bank_text: "JOE'S MARKET #12"
              bankrule: "*"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Groceries
            """))
        # bank_text is still what rules match on afterwards.
        _, out, _ = lg.run()
        self.assertIn("0 categorized", out)

    def test_category_rule_can_set_payee(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "JOE'S*"
              direction: "out"
              name: "Groceries"
              set-payee: "Joe's Market"
            """, """\
            2026-03-02 * "JOE'S MARKET #12"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Uncategorized      13.11 USD
            2026-03-03 * "Mom" "JOE'S MARKET #12"
              Liabilities:Cards:Rewards  -5.00 USD
              Expenses:Uncategorized      5.00 USD
            """)
        code, out, err = lg.run()
        self.assertEqual(code, 0, err)
        self.assertIn("2 categorized, 1 payees set", out)
        self.assertEqual(lg.read(), textwrap.dedent("""\
            2026-03-02 * "Joe's Market" ""
              bank_text: "JOE'S MARKET #12"
              bankrule: "Groceries"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Groceries          13.11 USD
            2026-03-03 * "Mom" "JOE'S MARKET #12"
              bankrule: "Groceries"
              Liabilities:Cards:Rewards  -5.00 USD
              Expenses:Groceries          5.00 USD
            """))

    def test_hand_set_payee_is_kept(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule-payee" "Joe's Market"
              match: "JOE'S*"
            """, """\
            2026-03-02 * "Mom" "JOE'S MARKET #12"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Uncategorized      13.11 USD
            """)
        _, out, _ = lg.run()
        self.assertIn("0 payees set", out)

    def test_direction(self):
        rules = """\
            2026-01-01 custom "bankrule" Expenses:Shopping
              match: "ZELLE*"
              direction: "out"
            """
        lg = ledger(self, rules, """\
            2026-03-02 * "ZELLE FROM ALEX"
              Assets:Bank:Joint      500.00 USD
              Income:Uncategorized  -500.00 USD
            2026-03-03 * "ZELLE TO BOB"
              Assets:Bank:Joint      -20.00 USD
              Expenses:Uncategorized  20.00 USD
            """)
        _, out, _ = lg.run()
        self.assertIn("1 categorized", out)
        self.assertIn("Income:Uncategorized  -500.00 USD", lg.read())

    def test_first_match_wins_and_amount_range(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule" Expenses:Auto:Fuel
              match: "QUICKSTOP*"
              direction: "out"
              amount-min: 25
            2026-01-01 custom "bankrule" Expenses:Food:Snacks
              match: "QUICKSTOP*"
              direction: "out"
              amount-max: 25
            """, """\
            2026-03-02 * "QUICKSTOP #325"
              Assets:Bank:Joint      -40.00 USD
              Expenses:Uncategorized  40.00 USD
            2026-03-03 * "QUICKSTOP #325"
              Assets:Bank:Joint       -6.50 USD
              Expenses:Uncategorized   6.50 USD
            """)
        lg.run()
        text = lg.read()
        self.assertIn("Expenses:Auto:Fuel", text)
        self.assertIn("Expenses:Food:Snacks", text)

    def test_account_condition_and_date(self):
        lg = ledger(self, """\
            2026-03-01 custom "bankrule" Expenses:Groceries
              match: "*"
              direction: "out"
              account: "Liabilities:Cards:*"
            """, """\
            2026-02-28 * "OLD"
              Liabilities:Cards:Rewards  -1.00 USD
              Expenses:Uncategorized      1.00 USD
            2026-03-02 * "NEW"
              Liabilities:Cards:Rewards  -1.00 USD
              Expenses:Uncategorized      1.00 USD
            2026-03-02 * "OTHER BANK"
              Assets:Bank:Joint          -1.00 USD
              Expenses:Uncategorized      1.00 USD
            """)
        _, out, _ = lg.run()
        self.assertIn("1 categorized, 0 payees set, 2 still uncategorized", out)

    def test_limits(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule-limit" "Expenses:*" 500.00 USD
            2026-01-01 custom "bankrule-limit" "Expenses:Shopping" 50.00 USD
            2026-01-01 custom "bankrule" Expenses:Shopping
              match: "AMAZON*"
              direction: "both"
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "COSTCO*"
              direction: "out"
              amount-max: 900
            """, """\
            2026-03-02 * "AMAZON MKTPL"
              Assets:Bank:Joint      -80.00 USD
              Expenses:Uncategorized  80.00 USD
            2026-03-03 * "COSTCO"
              Assets:Bank:Joint      -800.00 USD
              Expenses:Uncategorized  800.00 USD
            """)
        _, out, err = lg.run()
        self.assertIn("1 categorized", out)
        self.assertIn("held for review", err)
        self.assertIn("Expenses:Shopping limit of 50.00 USD", err)

    def test_rule_errors_are_skipped(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "JOE'S*"
            2026-01-01 custom "bankrule" Expenses:Nope
              match: "JOE'S*"
              direction: "out"
            2026-01-01 custom "bankrule" Expenses:Groceries
              match-regex: "JOE'S ("
              direction: "out"
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "JOE'S*"
              direction: "out"
              amount_max: 5
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "JOE'S*"
              direction: "out"
            """, """\
            2026-03-02 * "JOE'S MARKET #12"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Uncategorized      13.11 USD
            """)
        code, out, err = lg.run()
        self.assertEqual(code, 0)
        self.assertIn("needs `direction`", err)
        self.assertIn("isn't open", err)
        self.assertIn("bad regular expression", err)
        self.assertIn("unknown field(s): amount_max", err)
        self.assertIn("1 categorized", out)
        self.assertIn("4 rule(s) skipped", out)

    def test_order_follows_includes(self):
        """Rules run in ledger order: a shared file included above the book's rules wins."""
        main = (ACCOUNTS + 'include "../shared.beancount"\ninclude "rules.beancount"\n'
                'include "imports/*.beancount"\n')
        files = {"shared.beancount": '2026-06-01 custom "bankrule" Expenses:Shopping\n'
                                     '  match: "TARGET*"\n  direction: "out"\n',
                 "book__rules.beancount": '2025-01-01 custom "bankrule" Expenses:Groceries\n'
                                          '  match: "TARGET*"\n  direction: "out"\n',
                 "book__imports__2026.beancount": '2026-07-02 * "TARGET 123"\n'
                                                  '  Assets:Bank:Joint      -9.00 USD\n'
                                                  '  Expenses:Uncategorized  9.00 USD\n'}
        lg = Ledger(self, "", **files)
        lg.main = lg.dir / "book" / "main.beancount"
        lg.main.write_text(main)
        lg.run()
        # The shared rule wins even though its date is later.
        self.assertIn("Expenses:Shopping", lg.read("book/imports/2026.beancount"))

    def test_dry_run_writes_nothing(self):
        imports = """\
            2026-03-02 * "JOE'S MARKET #12"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Uncategorized      13.11 USD
            """
        lg = ledger(self, """\
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "JOE'S*"
              direction: "out"
            """, imports)
        _, out, _ = lg.run(dry_run=True)
        self.assertIn("would change: 1 categorized", out)
        self.assertEqual(lg.read(), textwrap.dedent(imports))

    def test_no_placeholders_means_no_rules(self):
        lg = Ledger(self, '2026-01-01 open Expenses:Groceries\n')
        _, out, _ = lg.run()
        self.assertIn("nothing to do", out)

    def test_undo_when_edit_breaks_ledger(self):
        lg = ledger(self, """\
            2026-01-01 custom "bankrule" Expenses:Groceries
              match: "JOE'S*"
              direction: "out"
            """, """\
            2026-03-02 * "JOE'S MARKET #12"
              Liabilities:Cards:Rewards  -13.11 USD
              Expenses:Uncategorized      13.11 USD
            """)
        before = lg.read()
        calls = []

        def load(path):
            calls.append(path)
            entries, errors, opts = fakeledger.load_file(path)
            return entries, (["boom"] if len(calls) > 1 else []), opts

        out, err = io.StringIO(), io.StringIO()
        code = apply(str(lg.main), load=load, out=out, err=err)
        self.assertEqual(code, 1)
        self.assertIn("nothing changed", err.getvalue())
        self.assertEqual(lg.read(), before)


BUCKETS = """\
2026-01-01 open Assets:Bank:Savings
  buckets: "Rent, Gifts, Travel"
"""


def bucket_ledger(test, rules, imports):
    main = ACCOUNTS + BUCKETS + 'include "rules.beancount"\ninclude "imports.beancount"\n'
    return Ledger(test, main, **{"rules.beancount": rules, "imports.beancount": imports})


PAY = """\
    2026-03-02 * "ACME PAYROLL"
      Assets:Bank:Savings     700.00 USD
      Income:Uncategorized   -700.00 USD
    """


class BucketTests(unittest.TestCase):
    def rule(self, field):
        return f"""\
            2026-01-01 custom "bankrule" Income:Salary
              match: "ACME PAYROLL*"
              account: "Assets:Bank:Savings"
              direction: "in"
              name: "Pay"
              {field}
            2026-01-01 custom "bankrule" Income:Salary
              match: "ACME PAYROLL*"
              direction: "in"
              name: "Pay, no buckets"
            """

    def split_for(self, spec):
        lg = bucket_ledger(self, self.rule(f'bucket-split: "{spec}"'), PAY)
        code, out, err = lg.run()
        self.assertEqual(code, 0, err)
        found = [line.strip() for line in lg.read().splitlines() if "bucket-split" in line]
        return found[0] if found else None, err

    def test_fixed(self):
        split, _ = self.split_for("Rent 461, Gifts 25, Travel 214")
        self.assertEqual(split, 'bucket-split: "Rent 461, Gifts 25, Travel 214"')

    def test_remainder(self):
        split, _ = self.split_for("Rent 461, Gifts 25, Travel *")
        self.assertEqual(split, 'bucket-split: "Rent 461, Gifts 25, Travel 214.00"')

    def test_percent_rounding_goes_to_last(self):
        split, _ = self.split_for("Rent 33.333%, Gifts 33.333%, Travel 33.334%")
        self.assertEqual(split, 'bucket-split: "Rent 233.33, Gifts 233.33, Travel 233.34"')

    def test_mixed(self):
        split, _ = self.split_for("Gifts 100, Rent 50%, Travel *")
        self.assertEqual(split, 'bucket-split: "Gifts 100, Rent 300.00, Travel 300.00"')

    def test_zero_remainder_is_left_out(self):
        split, _ = self.split_for("Rent 700, Travel *")
        self.assertEqual(split, 'bucket-split: "Rent 700"')

    def test_bad_split_falls_through_with_warning(self):
        for spec in ["Rent 800, Travel *", "Rent 600", "Nope 700"]:
            split, err = self.split_for(spec)
            self.assertIsNone(split, spec)
            self.assertIn("warning:", err, spec)
            self.assertIn("skipped", err, spec)

    def test_single_bucket(self):
        lg = bucket_ledger(self, self.rule('bucket: "Travel"'), PAY)
        lg.run()
        text = lg.read()
        self.assertIn('bankrule: "Pay"\n  bucket: "Travel"', text)
        self.assertIn("Income:Salary", text)

    def test_no_bucketed_account_just_categorizes(self):
        imports = PAY.replace("Assets:Bank:Savings", "Assets:Bank:Joint")
        rules = """\
            2026-01-01 custom "bankrule" Income:Salary
              match: "ACME PAYROLL*"
              direction: "in"
              bucket: "Travel"
            """
        lg = bucket_ledger(self, rules, imports)
        code, out, err = lg.run()
        self.assertEqual(code, 0, err)
        self.assertNotIn("warning", err)
        self.assertIn("Income:Salary", lg.read())
        self.assertNotIn("bucket:", lg.read())

    def test_existing_bucket_meta_is_kept(self):
        imports = PAY.replace('ACME PAYROLL"\n', 'ACME PAYROLL"\n      bucket: "Gifts"\n')
        lg = bucket_ledger(self, self.rule('bucket: "Travel"'), imports)
        lg.run()
        text = lg.read()
        self.assertIn('bucket: "Gifts"', text)
        self.assertNotIn('bucket: "Travel"', text)
        self.assertIn('bankrule: "Pay"', text)

    def test_account_condition_sees_through_plugin_buckets(self):
        imports = PAY.replace("Assets:Bank:Savings     700", "Assets:Bank:Savings:Unallocated     700")
        lg = bucket_ledger(self, self.rule('bucket: "Travel"'), imports)
        lg.run()
        self.assertIn('bankrule: "Pay"', lg.read())

    def test_bad_fields_rejected_at_load(self):
        for field in ['bucket-split: "Rent *, Gifts *"', 'bucket-split: "Rent 50%"',
                      'bucket-split: "Rent 10, Rent 20"', 'bucket: "lower"']:
            lg = bucket_ledger(self, self.rule(field), PAY)
            code, out, err = lg.run()
            self.assertEqual(code, 0, field)
            self.assertIn("skipped", err, field)


if __name__ == "__main__":
    unittest.main()
