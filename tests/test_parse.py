import pytest

from core.models import League
from core.parse import Parsed, parse_margin, parse_total

NBA, NFL = League.NBA, League.NFL


@pytest.mark.parametrize(
    "text,expected",
    [
        ("by 6", 6),
        ("6", 6),
        ("6.5", 6.5),
        ("by 6.5 pts", 6.5),
        ("15+", 15),
        ("by 15+ easy", 15),
        ("by five", 5),
        ("Five", 5),
        ("twenty five", 25),
        ("twenty-two", 22),
        ("by thirteen", 13),
        ("5-8", 6.5),
        ("5 - 8", 6.5),
        ("5 to 8", 6.5),
        ("five to eight", 6.5),
        ("10–12", 11),
        ("tight one, like 3", 3),
        ("celtics by 6", 6),
        ("BOS by 6", 6),
        ("Sixers by 4", 4),
        ("76ers by 4", 4),
        ("they cover 7, maybe 10", 7),
        ("comfortably, 12ish", 12),
        ("by 3 in OT probably", 3),
        ("lakers win by like 9 cos AD is back", 9),
        ("by one", 1),
    ],
)
def test_margin_nba(text, expected):
    assert parse_margin(text, NBA).value == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("by 3", 3),
        ("a td, so 7", 7),
        ("Niners by 10", 10),
        ("49ers by 10", 10),
        ("by 14+", 14),
        ("3-7", 5),
        ("field goal game, 3", 3),
    ],
)
def test_margin_nfl(text, expected):
    assert parse_margin(text, NFL).value == expected


@pytest.mark.parametrize(
    "text,league,problem",
    [
        ("blowout", NBA, "unreadable"),
        ("idk close", NBA, "unreadable"),
        ("0", NBA, "out_of_range"),
        ("-3", NBA, "out_of_range"),
        ("by -4", NBA, "out_of_range"),
        ("66", NBA, "out_of_range"),
        ("60", NBA, None),
        ("51", NFL, "out_of_range"),
        ("50", NFL, None),
    ],
)
def test_margin_rejects(text, league, problem):
    p = parse_margin(text, league)
    assert p.problem == problem
    if problem:
        assert p.value is None


def test_margin_blank_is_none_without_problem():
    assert parse_margin("", NBA).value is None and parse_margin("", NBA).problem is None
    assert parse_margin(None, NBA).problem is None
    assert parse_margin("   ", NBA).problem is None


@pytest.mark.parametrize(
    "text,league,expected",
    [
        ("224", NBA, 224),
        ("around 224", NBA, 224),
        ("224.5", NBA, 224.5),
        ("220-230", NBA, 225),
        ("47", NFL, 47),
        ("o/u 44.5ish", NFL, 44.5),
        ("76ers game, 215", NBA, 215),
    ],
)
def test_total(text, league, expected):
    assert parse_total(text, league).value == expected


@pytest.mark.parametrize(
    "text,league,problem",
    [
        ("24", NBA, "out_of_range"),
        ("350", NBA, "out_of_range"),
        ("224", NFL, "out_of_range"),
        ("5", NFL, "out_of_range"),
        ("high scoring", NBA, "unreadable"),
    ],
)
def test_total_rejects(text, league, problem):
    p = parse_total(text, league)
    assert p.value is None and p.problem == problem


def test_total_range_edges():
    assert parse_total("150", NBA).value == 150
    assert parse_total("300", NBA).value == 300
    assert parse_total("10", NFL).value == 10
    assert parse_total("100", NFL).value == 100


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1 score", 6), ("one score game", 6), ("a score", 6), ("two scores", 12.5), ("2 possessions", 12.5),
        ("3 scores", 21), ("4 scores", 21), ("a field goal", 3), ("fg", 3), ("by 10", 10),
    ],
)
def test_nfl_margins_in_scores(text, value):
    assert parse_margin(text, League.NFL) == Parsed(value)


def test_scores_only_mean_something_in_the_nfl():
    assert parse_margin("2 scores", League.NBA) == Parsed(2)
    assert parse_margin("0 scores", League.NFL) == Parsed(None, "out_of_range")
