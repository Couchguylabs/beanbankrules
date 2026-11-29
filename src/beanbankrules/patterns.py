"""Simple patterns: whole text, ignoring case, `*` = any text, `|` = alternatives."""
import re


def compile_pattern(pattern: str) -> re.Pattern:
    alternatives = [alt.strip() for alt in pattern.split("|")]
    if any(not alt for alt in alternatives):
        raise ValueError(f"empty alternative in pattern {pattern!r}")
    parts = ["(?:" + ".*".join(re.escape(piece) for piece in alt.split("*")) + ")"
             for alt in alternatives]
    return re.compile("|".join(parts), re.IGNORECASE | re.DOTALL)


def compile_regex(regex: str) -> re.Pattern:
    try:
        return re.compile(regex, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"bad regular expression {regex!r}: {exc}") from None


def matches(compiled: re.Pattern, text: str | None) -> bool:
    return compiled.fullmatch((text or "").strip()) is not None


def specificity(pattern: str) -> int:
    """How specific a limit pattern is: the length of its text before the first `*`."""
    return len(pattern.split("*", 1)[0])
