"""Read bank rules, payee rules, limits, and placeholders from a ledger's custom directives."""
import datetime
import glob
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal

from .buckets import Piece, account_buckets, bank_account, check_name, parse_split
from .patterns import compile_pattern, compile_regex, matches, specificity

PLACEHOLDER = "bankrule-placeholder"
PAYEE = "bankrule-payee"
RULE = "bankrule"
LIMIT = "bankrule-limit"

DIRECTIONS = ("in", "out", "both")
_COMMON_KEYS = {"match", "match-regex", "not-match", "account",
                "amount", "amount-min", "amount-max", "name"}
RULE_KEYS = _COMMON_KEYS | {"payee", "direction", "set-payee", "bucket", "bucket-split"}
PAYEE_KEYS = _COMMON_KEYS | {"direction"}
IGNORED_META = {"filename", "lineno"}


@dataclass
class Rule:
    """A bank rule or payee rule: conditions plus what to set when they all match."""
    kind: str                      # RULE or PAYEE
    value: str                     # target account (RULE) or payee name (PAYEE)
    date: datetime.date
    name: str
    filename: str
    lineno: int
    match: re.Pattern | None = None
    not_match: re.Pattern | None = None
    payee: re.Pattern | None = None
    account: re.Pattern | None = None
    direction: str = "both"
    amount: Decimal | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    set_payee: str | None = None   # a category rule can also set the payee
    bucket: str | None = None      # `bucket:` metadata to write
    bucket_split: list[Piece] | None = None   # `bucket-split:`, worked out per transaction

    @property
    def where(self) -> str:
        return f"{os.path.basename(self.filename)}:{self.lineno}"

    def applies(self, txn, posting, bank_text: str, account_of=lambda a: a) -> bool:
        """Do all of this rule's conditions match this placeholder posting?

        `account_of` maps a posting's account to the one `account:` is checked
        against (a bucket sub-account made by beanbuckets -> its real account)."""
        if txn.date < self.date:
            return False
        number = posting.units.number
        if self.direction == "out" and number < 0:
            return False
        if self.direction == "in" and number > 0:
            return False
        size = abs(number)
        if self.amount is not None and size != self.amount:
            return False
        if self.amount_min is not None and size < self.amount_min:
            return False
        if self.amount_max is not None and size > self.amount_max:
            return False
        if self.match is not None and not matches(self.match, bank_text):
            return False
        if self.not_match is not None and matches(self.not_match, bank_text):
            return False
        if self.payee is not None and not matches(self.payee, txn.payee):
            return False
        if self.account is not None and not any(
                p is not posting and matches(self.account, account_of(p.account))
                for p in txn.postings):
            return False
        return True


@dataclass
class Limit:
    pattern: str
    compiled: re.Pattern
    number: Decimal
    currency: str


@dataclass
class Config:
    placeholders: set[str] = field(default_factory=set)
    payee_rules: list[Rule] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    limits: list[Limit] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    buckets: dict[str, set[str]] = field(default_factory=dict)   # account -> bucket names

    def bank_account(self, account: str) -> str:
        return bank_account(account, self.buckets)

    def limit_for(self, account: str, currency: str) -> Limit | None:
        """The most specific limit covering this account, in this currency."""
        found = [lim for lim in self.limits
                 if lim.currency == currency and matches(lim.compiled, account)]
        return max(found, key=lambda lim: specificity(lim.pattern), default=None)


def kind(entry) -> str:
    return type(entry).__name__


def _values(entry):
    """A custom directive's values as plain Python values."""
    return [getattr(v, "value", v) for v in entry.values]


def _number(value) -> Decimal:
    number = getattr(value, "number", value)   # `500` or `500.00 USD`
    if isinstance(number, bool) or not isinstance(number, (int, Decimal)):
        raise ValueError(f"expected a number, got {value!r}")
    return Decimal(number)


def _text(value, key) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"`{key}` must be text in quotes")
    return value


def _build_rule(entry, rule_kind: str, open_accounts: set[str]) -> Rule:
    values = _values(entry)
    if len(values) != 1 or not isinstance(values[0], str):
        what = "a target account" if rule_kind == RULE else "a payee name in quotes"
        raise ValueError(f"needs {what}")
    value = values[0]
    if rule_kind == RULE and value not in open_accounts:
        raise ValueError(f"target account {value} isn't open")

    meta = {k: v for k, v in entry.meta.items() if k not in IGNORED_META}
    allowed = RULE_KEYS if rule_kind == RULE else PAYEE_KEYS
    unknown = sorted(set(meta) - allowed)
    if unknown:
        raise ValueError(f"unknown field(s): {', '.join(unknown)}")
    if ("match" in meta) == ("match-regex" in meta):
        raise ValueError("needs exactly one of `match` or `match-regex`")

    rule = Rule(kind=rule_kind, value=value, date=entry.date, name="",
                filename=entry.meta["filename"], lineno=entry.meta["lineno"])
    if "match" in meta:
        rule.match = compile_pattern(_text(meta["match"], "match"))
    else:
        rule.match = compile_regex(_text(meta["match-regex"], "match-regex"))
    for key, attr in (("not-match", "not_match"), ("payee", "payee"), ("account", "account")):
        if key in meta:
            setattr(rule, attr, compile_pattern(_text(meta[key], key)))

    if rule_kind == RULE and "direction" not in meta:
        raise ValueError('needs `direction`: "in", "out", or "both"')
    if "direction" in meta:
        if meta["direction"] not in DIRECTIONS:
            raise ValueError('`direction` must be "in", "out", or "both"')
        rule.direction = meta["direction"]

    for key, attr in (("amount", "amount"), ("amount-min", "amount_min"),
                      ("amount-max", "amount_max")):
        if key in meta:
            try:
                setattr(rule, attr, abs(_number(meta[key])))
            except ValueError as exc:
                raise ValueError(f"`{key}`: {exc}") from None

    if "set-payee" in meta:
        rule.set_payee = _text(meta["set-payee"], "set-payee")

    if "bucket" in meta and "bucket-split" in meta:
        raise ValueError("has both `bucket` and `bucket-split`")
    if "bucket" in meta:
        rule.bucket = check_name(_text(meta["bucket"], "bucket"))
    if "bucket-split" in meta:
        rule.bucket_split = parse_split(_text(meta["bucket-split"], "bucket-split"))

    rule.name = (_text(meta["name"], "name") if "name" in meta
                 else meta.get("match") or meta.get("match-regex"))
    return rule


def _build_limit(entry) -> Limit:
    values = _values(entry)
    if len(values) != 2 or not isinstance(values[0], str) or not hasattr(values[1], "currency"):
        raise ValueError('expected: custom "bankrule-limit" "PATTERN" AMOUNT CURRENCY')
    pattern, amount = values
    return Limit(pattern, compile_pattern(pattern), abs(amount.number), amount.currency)


def file_order(ledger: str) -> dict[str, int]:
    """Every file in the ledger, in reading order: each include where it sits."""
    order: dict[str, int] = {}
    include = re.compile(r'^include\s+"((?:[^"\\]|\\.)*)"')

    def visit(path: str) -> None:
        path = os.path.realpath(path)
        if path in order:
            return
        order[path] = len(order)
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return
        for line in lines:
            found = include.match(line)
            if found:
                target = os.path.join(os.path.dirname(path), found.group(1))
                for match in sorted(glob.glob(target)):
                    visit(match)

    visit(ledger)
    return order


def load_config(entries, ledger: str) -> Config:
    """Collect placeholders, rules (in ledger order), and limits."""
    config = Config()
    open_accounts = {e.account for e in entries if kind(e) == "Open"}
    config.buckets = account_buckets(entries)
    order = file_order(ledger)

    def position(entry):
        name = os.path.realpath(entry.meta.get("filename", ""))
        return (order.get(name, len(order)), name, entry.meta.get("lineno", 0))

    customs = sorted((e for e in entries if kind(e) == "Custom"
                      and e.type in (PLACEHOLDER, PAYEE, RULE, LIMIT)), key=position)
    for entry in customs:
        where = f"{os.path.basename(entry.meta.get('filename', '?'))}:{entry.meta.get('lineno', '?')}"
        try:
            if entry.type == PLACEHOLDER:
                values = _values(entry)
                if len(values) != 1 or not isinstance(values[0], str):
                    raise ValueError("needs one account")
                config.placeholders.add(values[0])
            elif entry.type == LIMIT:
                config.limits.append(_build_limit(entry))
            else:
                rule = _build_rule(entry, entry.type, open_accounts)
                (config.rules if entry.type == RULE else config.payee_rules).append(rule)
        except ValueError as exc:
            config.errors.append(f"{where}: {entry.type} skipped: {exc}")
    return config
