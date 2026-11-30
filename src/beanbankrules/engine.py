"""Decide what the rules change. Pure logic: entries in, a list of changes out."""
from dataclasses import dataclass, field

from .rules import Config, Rule, kind

BANK_TEXT = "bank_text"
BANKRULE = "bankrule"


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


@dataclass
class Result:
    changes: list[TxnChange] = field(default_factory=list)
    uncategorized: int = 0               # placeholder postings left after the rules
    held: list[str] = field(default_factory=list)   # matched, but over a limit

    @property
    def categorized(self) -> int:
        return sum(len(c.postings) for c in self.changes)

    @property
    def payees(self) -> int:
        return sum(c.payee is not None for c in self.changes)


def bank_text(txn) -> str:
    return txn.meta.get(BANK_TEXT) or txn.narration or ""


def _first(rules, txn, posting, text):
    return next((r for r in rules if r.applies(txn, posting, text)), None)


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
                rule = _first(config.payee_rules, txn, posting, text)
                if rule:
                    change.payee, change.payee_rule = rule.value, rule
                    change.move_bank_text = BANK_TEXT not in txn.meta and bool(txn.narration)
                    txn = txn._replace(payee=rule.value)   # category rules see the new payee
                    break

        # 2. Category rules, one placeholder posting at a time.
        for posting in placeholders:
            rule = _first(config.rules, txn, posting, text)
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

        if change.postings and BANKRULE not in txn.meta:
            change.add_bankrule = change.postings[0].rule.name
        if change.payee is not None or change.postings:
            result.changes.append(change)
    return result
