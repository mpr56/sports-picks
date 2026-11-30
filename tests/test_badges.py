import json

import pytest

from messaging.discord import badges


@pytest.fixture
def badge_file(tmp_path, monkeypatch):
    path = tmp_path / "badges.json"
    monkeypatch.setattr(badges, "BADGES_FILE", path)
    badges._load.cache_clear()
    yield path
    badges._load.cache_clear()


def test_emoji_and_inline(badge_file):
    badge_file.write_text(json.dumps({"NBA": {"BOS": "123"}}))
    assert badges.emoji("NBA", "BOS") == {"id": "123", "name": "nba_bos"}
    assert badges.inline("NBA", "BOS") == "<:nba_bos:123> "
    assert badges.emoji("NBA", "LAL") is None and badges.inline("NFL", "BOS") == ""


def test_missing_or_broken_file_means_no_badges(badge_file):
    assert badges.emoji("NBA", "BOS") is None
    badge_file.write_text("{not json")
    badges._load.cache_clear()
    assert badges.inline("NBA", "BOS") == ""


def test_shipped_badges_cover_known_teams():
    from core.teams import TEAMS

    badges._load.cache_clear()
    shipped = badges._load()
    for league, ids in shipped.items():
        assert set(ids) <= set(TEAMS[league])
        assert all(i.isdigit() for i in ids.values())
