import pytest

from core.models import League
from core.teams import NBA, NFL, match_lean
from tests.conftest import make_game


def nba(away="LAL", home="BOS", away_name="Los Angeles Lakers", home_name="Boston Celtics"):
    g = make_game(home=home, away=away)
    g.away_name, g.home_name = away_name, home_name
    return g


@pytest.mark.parametrize(
    "text,expected",
    [
        ("BOS", "BOS"),
        ("bos", "BOS"),
        ("Celtics", "BOS"),
        ("the celtics", "BOS"),
        ("Boston", "BOS"),
        ("Cs", "BOS"),
        ("lakers", "LAL"),
        ("LAL", "LAL"),
        ("LA", "LAL"),
        ("leaning lakers I guess", "LAL"),
        ("Los Angeles", "LAL"),
    ],
)
def test_match_by_abbr_city_name_alias(text, expected):
    assert match_lean(text, nba()) == expected


@pytest.mark.parametrize("text", ["", "  ", None, "no idea", "Knicks", "BOS or LAL", "lakers or celtics", "idk"])
def test_no_lean(text):
    assert match_lean(text, nba()) is None


def test_ambiguous_city_between_two_la_teams():
    g = nba(away="LAC", home="LAL", away_name="LA Clippers", home_name="Los Angeles Lakers")
    assert match_lean("LA", g) is None
    assert match_lean("Clips", g) == "LAC"
    assert match_lean("lakers", g) == "LAL"


def test_sixers_and_niners():
    g = nba(away="PHI", home="NY", away_name="Philadelphia 76ers", home_name="New York Knicks")
    assert match_lean("Sixers", g) == "PHI"
    assert match_lean("76ers", g) == "PHI"
    assert match_lean("nyk", g) == "NY"

    sf = make_game(league=League.NFL, away="SF", home="SEA")
    sf.away_name, sf.home_name = "San Francisco 49ers", "Seattle Seahawks"
    assert match_lean("Niners", sf) == "SF"
    assert match_lean("seahawks", sf) == "SEA"


def test_new_orleans_abbreviation_only_in_capitals():
    g = nba(away="NO", home="SAC", away_name="New Orleans Pelicans", home_name="Sacramento Kings")
    assert match_lean("NO", g) == "NO"
    assert match_lean("pels", g) == "NO"
    assert match_lean("no idea", g) is None


def test_unknown_team_falls_back_to_display_name():
    g = nba(away="XYZ", home="BOS", away_name="Seattle Supersonics")
    assert match_lean("sonics", g) is None  # partial nickname isn't a match
    assert match_lean("Supersonics", g) == "XYZ"
    assert match_lean("seattle", g) == "XYZ"


def test_maps_cover_every_espn_abbreviation_in_fixtures():
    from core.fixtures import parse_scoreboard
    from tests.conftest import load

    for name, league, table in [
        ("nba_day.json", League.NBA, NBA),
        ("nba_scheduled.json", League.NBA, NBA),
        ("nfl_sunday.json", League.NFL, NFL),
        ("nfl_monday.json", League.NFL, NFL),
    ]:
        for g in parse_scoreboard(load(name), league):
            assert g.home in table and g.away in table, (name, g.home, g.away)


def test_league_tables_have_expected_size():
    assert len(NBA) == 30 and len(NFL) == 32


def test_every_team_has_a_badge_colour():
    import re

    from core.teams import COLORS, TEAMS

    for league, teams in TEAMS.items():
        assert set(COLORS[league]) == set(teams), league
        assert all(re.fullmatch(r"#[0-9A-F]{6}", c) for c in COLORS[league].values())
