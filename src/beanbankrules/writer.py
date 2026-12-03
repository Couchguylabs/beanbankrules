"""Rewrite ledger files in place, touching only the lines a change needs."""
import re
from collections import defaultdict

from .engine import BANK_TEXT, BANKRULE, TxnChange

_STRING = r'"(?:[^"\\]|\\.)*"'
HEADER = re.compile(rf'^(\d{{4}}-\d\d-\d\d\s+\S+\s+)({_STRING})(?:(\s+)({_STRING}))?(.*)$', re.S)


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class WriteError(Exception):
    pass


def _indent(lines: list[str], index: int) -> str:
    if index + 1 < len(lines):
        found = re.match(r"[ \t]+", lines[index + 1])
        if found:
            return found.group(0)
    return "  "


def _new_header(line: str, change: TxnChange) -> tuple[str, str]:
    """The header line with the new payee, and the original narration literal."""
    found = HEADER.match(line)
    if not found:
        raise WriteError(f"line {change.lineno} doesn't look like a transaction header")
    prefix, first, space, second, rest = found.groups()
    narration = second if second is not None else first
    new_narration = '""' if change.move_bank_text else narration
    return f"{prefix}{quote(change.payee)} {new_narration}{rest}", narration


def _new_posting(line: str, old: str, new: str, lineno: int) -> str:
    found = re.match(rf"^(\s+(?:[!*]\s+)?)({re.escape(old)})(\s*)(.*)$", line, re.S)
    if not found:
        raise WriteError(f"line {lineno} doesn't have the posting {old}")
    lead, _, gap, rest = found.groups()
    if rest.strip():   # keep the amount column lined up where possible
        gap = " " * max(2, len(gap) - (len(new) - len(old)))
    return f"{lead}{new}{gap}{rest}"


def rewrite(changes: list[TxnChange]) -> dict[str, str]:
    """Apply changes to their files. Returns each file's original text, for undo."""
    by_file: dict[str, list[TxnChange]] = defaultdict(list)
    for change in changes:
        by_file[change.filename].append(change)

    originals: dict[str, str] = {}
    try:
        for filename, file_changes in by_file.items():
            with open(filename, encoding="utf-8", newline="") as f:
                original = f.read()
            lines = original.splitlines(keepends=True)
            newline = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
            inserts: list[tuple[int, list[str]]] = []   # (after index, new lines)

            for change in file_changes:
                i = change.lineno - 1
                for posting in change.postings:
                    j = posting.lineno - 1
                    lines[j] = _new_posting(lines[j], posting.old_account,
                                            posting.new_account, posting.lineno)
                new_meta = []
                indent = _indent(lines, i)
                if change.payee is not None:
                    lines[i], narration = _new_header(lines[i], change)
                    if change.move_bank_text:
                        new_meta.append(f"{indent}{BANK_TEXT}: {narration}{newline}")
                if change.add_bankrule:
                    new_meta.append(f"{indent}{BANKRULE}: {quote(change.add_bankrule)}{newline}")
                for key, value in change.add_meta:
                    new_meta.append(f"{indent}{key}: {quote(value)}{newline}")
                if new_meta:
                    inserts.append((i, new_meta))

            for i, new_meta in sorted(inserts, reverse=True):
                lines[i + 1:i + 1] = new_meta
            originals[filename] = original
            with open(filename, "w", encoding="utf-8", newline="") as f:
                f.write("".join(lines))
    except Exception:
        restore(originals)
        raise
    return originals


def restore(originals: dict[str, str]) -> None:
    for filename, text in originals.items():
        with open(filename, "w", encoding="utf-8", newline="") as f:
            f.write(text)
