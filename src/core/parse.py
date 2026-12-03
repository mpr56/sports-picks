"""Free-text parsing for margins and totals typed into the pick modals, plus
the fixed margin ranges offered in the v3 dropdown."""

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


# NFL margins typed as scores: "1 score", "two possessions", "a field goal".
_SCORES_RE = re.compile(r"\b(a|an|one|two|three|four|\d+)\s*(?:-\s*)?(?:score|possession|poss)s?\b")
_FIELD_GOAL_RE = re.compile(r"\b(?:field goal|fg)\b")
_COUNT_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4}


def _nfl_scores(text: str) -> float | None:
    """'2 scores' -> the middle of the 2-score range; 'a field goal' -> 3."""
    low = text.lower()
    if m := _SCORES_RE.search(low):
        count = _COUNT_WORDS.get(m.group(1)) or int(m.group(1))
        if count < 1:
            return None
        return range_by_index(League.NFL, min(count + 1, len(RANGES[League.NFL]))).mid
    if _FIELD_GOAL_RE.search(low):
        return 3
    return None


def parse_margin(text: str | None, league: League) -> Parsed:
    if not text or not text.strip():
        return Parsed(None)
    if league == League.NFL and (scores := _nfl_scores(text)) is not None:
        return Parsed(tidy(scores))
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


# --- margin ranges (v3 dropdown) ---------------------------------------------
#
# Each range is stored as a single number (`mid`) so the v2 margin stats keep
# working, and its label ("4–6") goes in pick_margin_text. A saved margin text
# that matches a label is how we tell a range pick from an exact one.
#
# NFL ranges count scores: a possession is worth up to 8 (touchdown + 2-point
# conversion), so "1 score" is 4–8, with the field-goal game split out.


@dataclass(frozen=True)
class MarginRange:
    index: int  # 1-based position in the dropdown
    lo: int
    hi: int | None  # None = open-ended ("11+")
    mid: float  # what gets stored as pick_margin
    name: str | None = None  # "1 score": shown in the dropdown, not stored

    @property
    def label(self) -> str:
        """The stored form ("4–8"). Saved picks match on this, so don't change it."""
        return f"{self.lo}–{self.hi}" if self.hi is not None else f"{self.lo}+"

    @property
    def display(self) -> str:
        """Dropdown text: "1 score (4–8)", or just "4–6" when there's no name."""
        return f"{self.name} ({self.label})" if self.name else self.label

    def contains(self, margin: float | None) -> bool:
        return margin is not None and margin >= self.lo and (self.hi is None or margin <= self.hi)


RANGES: dict[League, tuple[MarginRange, ...]] = {
    League.NBA: (MarginRange(1, 1, 3, 2), MarginRange(2, 4, 6, 5), MarginRange(3, 7, 10, 8.5), MarginRange(4, 11, None, 13)),
    League.NFL: (
        MarginRange(1, 1, 3, 2, "a field goal"),
        MarginRange(2, 4, 8, 6, "1 score"),
        MarginRange(3, 9, 16, 12.5, "2 scores"),
        MarginRange(4, 17, None, 21, "3+ scores"),  # 21: a typical 3-score margin, not a midpoint
    ),
}


def range_by_index(league: League, index: int) -> MarginRange | None:
    return next((r for r in RANGES[League(league)] if r.index == index), None)


def range_for(margin: float | None, league: League) -> MarginRange | None:
    """The range a margin falls in. Half-points round towards the lower range
    (3.5 is in 1–3), so every positive margin lands somewhere."""
    if margin is None or margin <= 0:
        return None
    return next(r for r in RANGES[League(league)] if r.hi is None or margin <= r.hi + 0.5)


def range_by_label(text: str | None, league: League) -> MarginRange | None:
    """The range whose label this is ("4–6" or "4-6"), or None for anything else."""
    if not text:
        return None
    norm = text.strip().replace("-", "–")
    return next((r for r in RANGES[League(league)] if r.label == norm), None)
