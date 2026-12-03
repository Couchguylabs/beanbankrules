"""Bucket fields on rules: parse `bucket` / `bucket-split`, and work out exact amounts.

Rules only write metadata; the beanbuckets plugin (optional) turns it into
buckets. Here a split can use fixed amounts, percentages and one `*` remainder;
what gets written is always exact amounts that add up to the bank amount.
"""
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

UNALLOCATED = "Unallocated"
NAME = re.compile(r"^[A-Z0-9][A-Za-z0-9-]*$")
CENT = Decimal("0.01")


@dataclass
class Piece:
    name: str
    kind: str            # "fixed", "percent" or "rest"
    value: Decimal | None


def check_name(name: str) -> str:
    if not NAME.match(name):
        raise ValueError(f"bucket name {name!r} isn't a valid account name part")
    return name


def parse_split(text: str) -> list[Piece]:
    pieces = []
    for part in text.split(","):
        bits = part.split()
        if len(bits) != 2:
            raise ValueError(f"`bucket-split` piece {part.strip()!r} should be `Name amount`, "
                             "`Name N%` or `Name *`")
        name, raw = check_name(bits[0]), bits[1]
        if raw == "*":
            pieces.append(Piece(name, "rest", None))
            continue
        percent = raw.endswith("%")
        try:
            value = Decimal(raw[:-1] if percent else raw)
        except InvalidOperation:
            raise ValueError(f"`bucket-split` amount {raw!r} isn't a number") from None
        if value <= 0 or (percent and value > 100):
            raise ValueError(f"`bucket-split` amount {raw!r} is out of range")
        pieces.append(Piece(name, "percent" if percent else "fixed", value))
    if len({p.name for p in pieces}) != len(pieces):
        raise ValueError("`bucket-split` names a bucket twice")
    rests = [p for p in pieces if p.kind == "rest"]
    if len(rests) > 1:
        raise ValueError("`bucket-split` can have only one `*`")
    percents = [p.value for p in pieces if p.kind == "percent"]
    if percents and not rests and sum(percents) != 100:
        raise ValueError("`bucket-split` percentages must total 100% unless there's a `*`")
    if sum(percents) > 100:
        raise ValueError("`bucket-split` percentages total more than 100%")
    return pieces


def work_out(pieces: list[Piece], total: Decimal) -> list[tuple[str, Decimal]]:
    """Exact amounts for a bank amount `total` (positive). Raises ValueError if it can't."""
    fixed = sum((p.value for p in pieces if p.kind == "fixed"), Decimal(0))
    if fixed > total:
        raise ValueError(f"fixed amounts ({fixed}) are more than the {total} transaction")
    left = total - fixed
    amounts = {}
    for p in pieces:
        if p.kind == "fixed":
            amounts[p.name] = p.value
        elif p.kind == "percent":
            amounts[p.name] = (left * p.value / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    rest = next((p for p in pieces if p.kind == "rest"), None)
    gap = total - sum(amounts.values(), Decimal(0))
    if rest is not None:
        if gap < 0:
            raise ValueError("the split is more than the transaction")
        amounts[rest.name] = gap
    elif any(p.kind == "percent" for p in pieces):
        amounts[pieces[-1].name] += gap           # rounding goes to the last bucket listed
    elif gap != 0:
        raise ValueError(f"the split adds up to {total - gap}, not {total}")
    out = [(p.name, amounts[p.name]) for p in pieces if amounts[p.name] != 0]
    if any(n < 0 for _, n in out):
        raise ValueError("a bucket would get a negative amount")
    return out


def format_split(amounts: list[tuple[str, Decimal]]) -> str:
    return ", ".join(f"{name} {number}" for name, number in amounts)


def account_buckets(entries) -> dict[str, set[str]]:
    """Accounts whose `open` declares buckets -> their names (plus Unallocated)."""
    found = {}
    for entry in entries:
        if type(entry).__name__ != "Open":
            continue
        raw = (entry.meta or {}).get("buckets")
        if isinstance(raw, str) and entry.account.startswith("Assets:"):
            found[entry.account] = {n.strip() for n in raw.split(",") if n.strip()} | {UNALLOCATED}
    return found


def bank_account(account: str, buckets: dict[str, set[str]]) -> str:
    """The real account for a posting, also when the beanbuckets plugin moved it
    into a bucket sub-account."""
    if account in buckets:
        return account
    parent, _, last = account.rpartition(":")
    if parent in buckets and last in buckets[parent]:
        return parent
    return account
