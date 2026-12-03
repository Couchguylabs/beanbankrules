"""Decide what the rules change. Pure logic: entries in, a list of changes out."""
from dataclasses import dataclass, field
from decimal import Decimal

from .buckets import format_split, work_out
from .rules import Config, Rule, kind

BANK_TEXT = "bank_text"
BANKRULE = "bankrule"
BUCKET_KEYS = ("bucket", "bucket-split")


@dataclass
class PostingChange:
    lineno: int
    old_account: str
    new_account: str
    rule: Rule


@dataclass
class TxnChange:
    """Everything that changes on one transaction."""
    filename: str
    lineno: int
    date: object
    bank_text: str
    payee: str | None = None             # set by a payee rule
    payee_rule: Rule | None = None
    move_bank_text: bool = False         # narration -> bank_text metadata
    postings: list[PostingChange] = field(default_factory=list)
    add_bankrule: str | None = None      # `bankrule:` metadata to add
    add_meta: list[tuple[str, str]] = field(default_factory=list)   # e.g. bucket metadata


@dataclass
class Result:
    changes: list[TxnChange] = field(default_factory=list)
    uncategorized: int = 0               # placeholder postings left after the rules
    held: list[str] = field(default_factory=list)   # matched, but over a limit
    warnings: list[str] = field(default_factory=list)   # rules skipped for a transaction

    @property
    def categorized(self) -> int:
        return sum(len(c.postings) for c in self.changes)

    @property
    def payees(self) -> int:
        return sum(c.payee is not None for c in self.changes)


def bank_text(txn) -> str:
    return txn.meta.get(BANK_TEXT) or txn.narration or ""


def _first(rules, txn, posting, text, config=None):
    account_of = config.bank_account if config else (lambda a: a)
    return next((r for r in rules if r.applies(txn, posting, text, account_of)), None)


def _bucket_meta(rule: Rule, txn, placeholder, config: Config) -> list[tuple[str, str]]:
    """The bucket metadata a rule writes on this transaction. ValueError if it can't."""
    if rule.bucket is None and rule.bucket_split is None:
        return []
    if any(key in txn.meta for key in BUCKET_KEYS):
        return []                                   # already set by hand: leave it
    totals: dict[str, Decimal] = {}
    for p in txn.postings:
        if p is placeholder or p.units is None or p.units.number is None:
            continue
        account = config.bank_account(p.account)
        if account in config.buckets:
            totals[account] = totals.get(account, Decimal(0)) + p.units.number
    if not totals:
        return []                                   # no bucketed account here: just categorize
    if len(totals) > 1:
        raise ValueError("the transaction has more than one account with `buckets:`")
    account, total = next(iter(totals.items()))
    names = config.buckets[account]
    if rule.bucket is not None:
        if rule.bucket not in names:
            raise ValueError(f"{rule.bucket!r} isn't one of {account}'s buckets")
        return [("bucket", rule.bucket)]
    for piece in rule.bucket_split:
        if piece.name not in names:
            raise ValueError(f"{piece.name!r} isn't one of {account}'s buckets")
    return [("bucket-split", format_split(work_out(rule.bucket_split, abs(total))))]


def _choose(rules, txn, posting, text, config, result):
    """The first rule that applies and whose bucket fields work for this transaction."""
    account_of = config.bank_account
    for rule in rules:
        if not rule.applies(txn, posting, text, account_of):
            continue
        try:
            return rule, _bucket_meta(rule, txn, posting, config)
        except ValueError as exc:
            result.warnings.append(f"{txn.date} {text!r}: rule {rule.name!r} ({rule.where}) "
                                   f"skipped: {exc}")
    return None, []


def plan(entries, config: Config) -> Result:
    result = Result()
    if not config.placeholders:
        return result

    for txn in entries:
        if kind(txn) != "Transaction" or "filename" not in txn.meta:
            continue
        placeholders = [p for p in txn.postings
                        if p.account in config.placeholders
                        and p.units is not None and p.units.number is not None
                        and (p.meta or {}).get("filename") == txn.meta["filename"]
                        and "lineno" in p.meta]   # skip entries made by plugins
        if not placeholders:
            continue

        text = bank_text(txn)
        change = TxnChange(filename=txn.meta["filename"], lineno=txn.meta["lineno"],
                           date=txn.date, bank_text=text)

        # 1. Payee rules: only when the payee is empty.
        if not txn.payee:
            for posting in placeholders:
                rule = _first(config.payee_rules, txn, posting, text, config)
                if rule:
                    change.payee, change.payee_rule = rule.value, rule
                    change.move_bank_text = BANK_TEXT not in txn.meta and bool(txn.narration)
                    txn = txn._replace(payee=rule.value)   # category rules see the new payee
                    break

        # 2. Category rules, one placeholder posting at a time.
        for posting in placeholders:
            rule, bucket_meta = _choose(config.rules, txn, posting, text, config, result)
            if rule is None:
                result.uncategorized += 1
                continue
            if rule.amount_max is None:
                limit = config.limit_for(rule.value, posting.units.currency)
                if limit and abs(posting.units.number) > limit.number:
                    result.uncategorized += 1
                    result.held.append(
                        f"{txn.date} {text!r} {abs(posting.units.number)} "
                        f"{posting.units.currency}: rule {rule.name!r} ({rule.where}) "
                        f"-> {rule.value} is over the {limit.pattern} limit of "
                        f"{limit.number} {limit.currency}")
                    continue
            if rule.set_payee and change.payee is None and not txn.payee:
                change.payee, change.payee_rule = rule.set_payee, rule
                change.move_bank_text = BANK_TEXT not in txn.meta and bool(txn.narration)
                txn = txn._replace(payee=rule.set_payee)
            change.postings.append(PostingChange(
                lineno=posting.meta["lineno"], old_account=posting.account,
                new_account=rule.value, rule=rule))
            if bucket_meta and not change.add_meta:
                change.add_meta = bucket_meta

        if change.postings and BANKRULE not in txn.meta:
            change.add_bankrule = change.postings[0].rule.name
        if change.payee is not None or change.postings:
            result.changes.append(change)
    return result
