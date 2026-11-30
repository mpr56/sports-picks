"""Free-text parsing for margins and totals typed into the pick modals."""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.models import League
from core.teams import all_names

MARGIN_CAP = {League.NBA: 60, League.NFL: 50}
TOTAL_RANGE = {League.NBA: (150, 300), League.NFL: (10, 100)}

_UNITS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
}
_TEENS = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30}

_NUM = r"\d+(?:\.\d+)?"
# Optional leading minus, a number, then optionally a range ("5-8", "5 to 8").
_NUMBER_RE = re.compile(rf"(?<![\d.])(-\s*)?({_NUM})(?:\s*(?:-|–|—|to)\s*({_NUM}))?")
_WORD_NUM_RE = re.compile(
    r"\b(?:(twenty|thirty)(?:[\s-]+(one|two|three|four|five|six|seven|eight|nine))?"
    r"|(ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
    r"|(one|two|three|four|five|six|seven|eight|nine))\b"
)


@dataclass(frozen=True)
class Parsed:
    value: float | None
    problem: str | None = None  # "unreadable" | "out_of_range" | None


def _words_to_digits(text: str) -> str:
    def repl(m: re.Match) -> str:
        tens, unit, teen, single = m.groups()
        if tens:
            return str(_TENS[tens] + (_UNITS[unit] if unit else 0))
        if teen:
            return str(_TEENS[teen])
        return str(_UNITS[single])

    return _WORD_NUM_RE.sub(repl, text)


def _clean(text: str, league: League) -> str:
    out = text.lower()
    for name in all_names(league):  # so "76ers by 5" doesn't read as 76
        out = re.sub(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z0-9])", " ", out)
    # Number words only count when no digits were typed, so "tight one, like 3" is 3.
    if not re.search(r"\d", out):
        out = _words_to_digits(out)
    return out


def _first_number(text: str) -> float | None:
    m = _NUMBER_RE.search(text)
    if not m:
        return None
    neg, a, b = m.groups()
    value = (float(a) + float(b)) / 2 if b else float(a)
    return -value if neg else value


def tidy(n: float | None) -> float | int | None:
    """6.0 -> 6, 6.5 -> 6.5."""
    if n is None:
        return None
    return int(n) if float(n).is_integer() else n


def parse_margin(text: str | None, league: League) -> Parsed:
    if not text or not text.strip():
        return Parsed(None)
    n = _first_number(_clean(text, league))
    if n is None:
        return Parsed(None, "unreadable")
    if n <= 0 or n > MARGIN_CAP[league]:
        return Parsed(None, "out_of_range")
    return Parsed(tidy(n))


def parse_total(text: str | None, league: League) -> Parsed:
    if not text or not text.strip():
        return Parsed(None)
    n = _first_number(_clean(text, league))
    if n is None:
        return Parsed(None, "unreadable")
    lo, hi = TOTAL_RANGE[league]
    if not lo <= n <= hi:
        return Parsed(None, "out_of_range")
    return Parsed(tidy(n))
