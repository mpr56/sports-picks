import pytest

from core.models import League
from core.parse import RANGES, range_by_index, range_by_label, range_for


def test_labels_and_midpoints():
    assert [(r.label, r.mid) for r in RANGES[League.NBA]] == [("1–3", 2), ("4–6", 5), ("7–10", 8.5), ("11+", 13)]
    assert [(r.label, r.mid) for r in RANGES[League.NFL]] == [("1–3", 2), ("4–7", 5.5), ("8–14", 11), ("15+", 18)]


@pytest.mark.parametrize("league", [League.NBA, League.NFL])
def test_midpoints_sit_in_their_own_range(league):
    for r in RANGES[league]:
        assert r.contains(r.mid)
        assert range_for(r.mid, league) == r


@pytest.mark.parametrize(
    ("margin", "league", "index"),
    [
        (1, League.NBA, 1), (3, League.NBA, 1), (3.5, League.NBA, 1), (4, League.NBA, 2),
        (6.5, League.NBA, 2), (7, League.NBA, 3), (10, League.NBA, 3), (11, League.NBA, 4), (40, League.NBA, 4),
        (3, League.NFL, 1), (7, League.NFL, 2), (7.5, League.NFL, 2), (14, League.NFL, 3), (15, League.NFL, 4),
    ],
)
def test_range_for(margin, league, index):
    assert range_for(margin, league).index == index


def test_range_for_nothing():
    assert range_for(None, League.NBA) is None
    assert range_for(0, League.NBA) is None


def test_contains_is_inclusive_and_open_ended():
    nba = RANGES[League.NBA]
    assert nba[0].contains(1) and nba[0].contains(3) and not nba[0].contains(4)
    assert not nba[0].contains(0) and not nba[0].contains(-2)
    assert nba[3].contains(11) and nba[3].contains(50) and not nba[3].contains(10)
    assert not nba[0].contains(None)


def test_range_by_label():
    assert range_by_label("4–6", League.NBA).index == 2
    assert range_by_label(" 4-6 ", League.NBA).index == 2
    assert range_by_label("15+", League.NFL).index == 4
    assert range_by_label("4–6", League.NFL) is None  # NFL's second range is 4–7
    assert range_by_label("by 6", League.NBA) is None
    assert range_by_label(None, League.NBA) is None


def test_range_by_index():
    assert range_by_index(League.NFL, 3).label == "8–14"
    assert range_by_index("NBA", 4).label == "11+"
    assert range_by_index(League.NBA, 5) is None
