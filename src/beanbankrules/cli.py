"""beanbankrules command line, and the beancron job."""
import argparse
import os
import sys
from pathlib import Path

from .engine import Result, plan
from .rules import load_config
from .writer import WriteError, restore, rewrite


def _load(ledger: str):
    from beancount import loader
    return loader.load_file(ledger)


def apply(ledger: str, dry_run: bool = False, verbose: bool = False, load=_load,
          out=sys.stdout, err=sys.stderr) -> int:
    """Run the rules on a ledger. Returns an exit code."""
    path = Path(ledger).expanduser().resolve()
    if not path.is_file():
        print(f"ledger not found: {path}", file=err)
        return 2
    entries, errors, _options = load(str(path))
    config = load_config(entries, str(path))
    for line in config.errors:
        print(line, file=err)
    if not config.placeholders:
        print(f"{path.parent.name}: no bankrule-placeholder accounts declared; nothing to do",
              file=out)
        return 0

    result: Result = plan(entries, config)
    if verbose or dry_run:
        for c in result.changes:
            what = []
            if c.payee is not None:
                what.append(f"payee {c.payee!r}")
            what += [f"{p.old_account} -> {p.new_account} ({p.rule.name})" for p in c.postings]
            what += [f"{key} {value!r}" for key, value in c.add_meta]
            print(f"  {c.date} {c.bank_text!r}: {', '.join(what)}", file=out)
    for line in result.held:
        print(f"held for review: {line}", file=err)
    for line in result.warnings:
        print(f"warning: {line}", file=err)

    if result.changes and not dry_run:
        try:
            originals = rewrite(result.changes)
        except (OSError, WriteError) as exc:
            print(f"nothing changed: {exc}", file=err)
            return 1
        # Undo everything if the edit made the ledger worse.
        _entries, new_errors, _options = load(str(path))
        if len(new_errors) > len(errors):
            restore(originals)
            print("nothing changed: the edits caused ledger errors:", file=err)
            for e in new_errors[len(errors):][:10]:
                print(f"  {getattr(e, 'message', e)}", file=err)
            return 1

    prefix = "would change: " if dry_run else ""
    print(f"{path.parent.name}: {prefix}{result.categorized} categorized, "
          f"{result.payees} payees set, {result.uncategorized} still uncategorized"
          + (f", {len(result.held)} held by limits" if result.held else "")
          + (f", {len(config.errors)} rule(s) skipped" if config.errors else ""), file=out)
    # A bad rule is skipped with a message above; the rest still ran, so that's a success.
    return 0


def job() -> int:
    """beancron job: LEDGER from the schedule entry's `ledger:`; `dry-run: "yes"` to preview."""
    ledger = os.environ.get("LEDGER")
    if not ledger:
        print("LEDGER isn't set (add `ledger:` to the schedule entry)", file=sys.stderr)
        return 2
    dry_run = os.environ.get("JOB_DRY_RUN", "").lower() in ("1", "yes", "true")
    return apply(ledger, dry_run=dry_run)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="beanbankrules",
                                     description="Bank rules for Beancount.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("apply", help="categorize uncategorized transactions")
    run.add_argument("ledger", help="the ledger's main file")
    run.add_argument("-n", "--dry-run", action="store_true", help="show changes, write nothing")
    run.add_argument("-v", "--verbose", action="store_true", help="list each change")
    args = parser.parse_args(argv)
    sys.exit(apply(args.ledger, dry_run=args.dry_run, verbose=args.verbose))


if __name__ == "__main__":
    main()
