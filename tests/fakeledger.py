"""A tiny stand-in for beancount's loader, enough for the tests.

Builds entries shaped like beancount.core.data (same class and field names),
with filename/lineno metadata, so the engine and writer run on real files.
"""
import datetime
import os
import re
from collections import namedtuple
from decimal import Decimal

Open = namedtuple("Open", "meta date account currencies booking")
Custom = namedtuple("Custom", "meta date type values")
Transaction = namedtuple("Transaction", "meta date flag payee narration tags links postings")
Posting = namedtuple("Posting", "account units cost price flag meta")
Amount = namedtuple("Amount", "number currency")
ValueType = namedtuple("ValueType", "value dtype")

STRING = r'"((?:[^"\\]|\\.)*)"'
TOKEN = re.compile(rf'{STRING}|(-?\d+(?:\.\d+)?)\s+([A-Z]+)|(-?\d+(?:\.\d+)?)|([A-Z][\w:-]*)')


def unquote(s):
    return re.sub(r"\\(.)", r"\1", s)


def meta_value(raw):
    raw = raw.strip()
    if raw.startswith('"'):
        return unquote(raw[1:-1])
    return Decimal(raw.split()[0])


def parse_file(path, entries, seen):
    path = os.path.realpath(path)
    if path in seen:
        return
    seen.add(path)
    lines = open(path, encoding="utf-8").read().splitlines()
    current = None
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith(";"):
            continue
        inc = re.match(rf'^include\s+{STRING}', line)
        if inc:
            import glob
            for p in sorted(glob.glob(os.path.join(os.path.dirname(path), inc.group(1)))):
                parse_file(p, entries, seen)
            continue
        head = re.match(r"^(\d{4}-\d\d-\d\d)\s+(\S+)\s*(.*)$", line)
        if head:
            current = None
            date = datetime.date.fromisoformat(head.group(1))
            meta = {"filename": path, "lineno": n}
            word, rest = head.group(2), head.group(3)
            if word == "open":
                current = Open(meta, date, rest.split()[0], None, None)
                entries.append(current)
            elif word == "custom":
                values = []
                for m in TOKEN.finditer(rest):
                    if m.group(1) is not None:
                        values.append(ValueType(unquote(m.group(1)), str))
                    elif m.group(2):
                        values.append(ValueType(Amount(Decimal(m.group(2)), m.group(3)), Amount))
                    elif m.group(4):
                        values.append(ValueType(Decimal(m.group(4)), Decimal))
                    else:
                        values.append(ValueType(m.group(5), "account"))
                ctype, values = values[0].value, values[1:]
                current = Custom(meta, date, ctype, values)
                entries.append(current)
            else:
                strings = [unquote(s) for s in re.findall(STRING, rest)]
                payee, narration = (None, strings[0]) if len(strings) == 1 else strings[:2]
                current = Transaction(meta, date, word, payee, narration, set(), set(), [])
                entries.append(current)
            continue
        kv = re.match(r"^\s+([a-z][\w-]*):\s*(.*)$", line)
        if kv and current is not None:
            current.meta[kv.group(1)] = meta_value(kv.group(2))
            continue
        post = re.match(r"^\s+([A-Z][\w:-]*)\s*(-?\d+(?:\.\d+)?)?\s*([A-Z]+)?", line)
        if post and isinstance(current, Transaction):
            units = Amount(Decimal(post.group(2)), post.group(3)) if post.group(2) else None
            current.postings.append(Posting(post.group(1), units, None, None, None,
                                            {"filename": path, "lineno": n}))
    return entries


def load_file(path):
    entries = parse_file(path, [], set())
    for i, e in enumerate(entries):   # fill in an elided amount, like beancount does
        if isinstance(e, Transaction):
            missing = [p for p in e.postings if p.units is None]
            if len(missing) == 1:
                total = sum(p.units.number for p in e.postings if p.units)
                cur = next(p.units.currency for p in e.postings if p.units)
                postings = [p._replace(units=Amount(-total, cur)) if p.units is None else p
                            for p in e.postings]
                entries[i] = e._replace(postings=postings)
    return entries, [], {}
