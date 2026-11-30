"""Team names, cities and nicknames per league, for matching free-text leans.

Keys are ESPN abbreviations. Each entry lists every way I might type the team:
city, nickname, common short names and other sites' abbreviations. Matching
is case-insensitive and whole-word.
"""

from __future__ import annotations

import re
from typing import Iterable

from core.models import Game, League

NBA: dict[str, list[str]] = {
    "ATL": ["Atlanta", "Hawks"],
    "BOS": ["Boston", "Celtics", "Cs", "Celts"],
    "BKN": ["Brooklyn", "Nets", "BRK"],
    "CHA": ["Charlotte", "Hornets", "CHO"],
    "CHI": ["Chicago", "Bulls"],
    "CLE": ["Cleveland", "Cavaliers", "Cavs"],
    "DAL": ["Dallas", "Mavericks", "Mavs"],
    "DEN": ["Denver", "Nuggets", "Nugs"],
    "DET": ["Detroit", "Pistons"],
    "GS": ["Golden State", "Warriors", "GSW", "Dubs"],
    "HOU": ["Houston", "Rockets"],
    "IND": ["Indiana", "Pacers"],
    "LAC": ["LA", "Los Angeles", "Clippers", "Clips"],
    "LAL": ["LA", "Los Angeles", "Lakers"],
    "MEM": ["Memphis", "Grizzlies", "Grizz"],
    "MIA": ["Miami", "Heat"],
    "MIL": ["Milwaukee", "Bucks"],
    "MIN": ["Minnesota", "Timberwolves", "Wolves", "Twolves"],
    "NO": ["New Orleans", "Pelicans", "Pels", "NOP", "NOLA"],
    "NY": ["New York", "Knicks", "NYK"],
    "OKC": ["Oklahoma City", "Thunder"],
    "ORL": ["Orlando", "Magic"],
    "PHI": ["Philadelphia", "Philly", "76ers", "Sixers"],
    "PHX": ["Phoenix", "Suns", "PHO"],
    "POR": ["Portland", "Trail Blazers", "Blazers"],
    "SAC": ["Sacramento", "Kings"],
    "SA": ["San Antonio", "Spurs", "SAS"],
    "TOR": ["Toronto", "Raptors", "Raps"],
    "UTAH": ["Utah", "Jazz", "UTA"],
    "WSH": ["Washington", "Wizards", "Wiz", "WAS"],
}

NFL: dict[str, list[str]] = {
    "ARI": ["Arizona", "Cardinals", "Cards"],
    "ATL": ["Atlanta", "Falcons"],
    "BAL": ["Baltimore", "Ravens"],
    "BUF": ["Buffalo", "Bills"],
    "CAR": ["Carolina", "Panthers"],
    "CHI": ["Chicago", "Bears"],
    "CIN": ["Cincinnati", "Bengals"],
    "CLE": ["Cleveland", "Browns"],
    "DAL": ["Dallas", "Cowboys"],
    "DEN": ["Denver", "Broncos"],
    "DET": ["Detroit", "Lions"],
    "GB": ["Green Bay", "Packers", "Pack", "GNB"],
    "HOU": ["Houston", "Texans"],
    "IND": ["Indianapolis", "Indy", "Colts"],
    "JAX": ["Jacksonville", "Jaguars", "Jags", "JAC"],
    "KC": ["Kansas City", "Chiefs", "KAN"],
    "LV": ["Las Vegas", "Vegas", "Raiders", "LVR"],
    "LAC": ["LA", "Los Angeles", "Chargers", "Bolts"],
    "LAR": ["LA", "Los Angeles", "Rams"],
    "MIA": ["Miami", "Dolphins", "Fins", "Phins"],
    "MIN": ["Minnesota", "Vikings", "Vikes"],
    "NE": ["New England", "Patriots", "Pats", "NWE"],
    "NO": ["New Orleans", "Saints", "NOLA"],
    "NYG": ["New York", "Giants", "G-Men"],
    "NYJ": ["New York", "Jets"],
    "PHI": ["Philadelphia", "Philly", "Eagles", "Birds"],
    "PIT": ["Pittsburgh", "Steelers"],
    "SF": ["San Francisco", "49ers", "Niners", "SFO"],
    "SEA": ["Seattle", "Seahawks"],
    "TB": ["Tampa Bay", "Tampa", "Buccaneers", "Bucs"],
    "TEN": ["Tennessee", "Titans"],
    "WSH": ["Washington", "Commanders", "WAS"],
}

TEAMS: dict[League, dict[str, list[str]]] = {League.NBA: NBA, League.NFL: NFL}

# Approximate primary colours, for the badge emoji (scripts/make_badges.py).
# Plain circles with the abbreviation, not logos.
COLORS: dict[League, dict[str, str]] = {
    League.NBA: {
        "ATL": "#C8102E", "BKN": "#2B2B2B", "BOS": "#007A33", "CHA": "#00788C", "CHI": "#CE1141",
        "CLE": "#860038", "DAL": "#00538C", "DEN": "#0E2240", "DET": "#C8102E", "GS": "#1D428A",
        "HOU": "#CE1141", "IND": "#002D62", "LAC": "#C8102E", "LAL": "#552583", "MEM": "#5D76A9",
        "MIA": "#98002E", "MIL": "#00471B", "MIN": "#0C2340", "NO": "#0C2340", "NY": "#F58426",
        "OKC": "#007AC1", "ORL": "#0077C0", "PHI": "#006BB6", "PHX": "#1D1160", "POR": "#E03A3E",
        "SA": "#8A8D8F", "SAC": "#5A2D81", "TOR": "#CE1141", "UTAH": "#002B5C", "WSH": "#002B5C",
    },
    League.NFL: {
        "ARI": "#97233F", "ATL": "#A71930", "BAL": "#241773", "BUF": "#00338D", "CAR": "#0085CA",
        "CHI": "#0B162A", "CIN": "#FB4F14", "CLE": "#311D00", "DAL": "#003594", "DEN": "#FB4F14",
        "DET": "#0076B6", "GB": "#203731", "HOU": "#03202F", "IND": "#002C5F", "JAX": "#006778",
        "KC": "#E31837", "LAC": "#0080C6", "LAR": "#003594", "LV": "#2B2B2B", "MIA": "#008E97",
        "MIN": "#4F2683", "NE": "#002244", "NO": "#D3BC8D", "NYG": "#0B2265", "NYJ": "#125740",
        "PHI": "#004C54", "PIT": "#FFB612", "SEA": "#002244", "SF": "#AA0000", "TB": "#D50A0A",
        "TEN": "#4B92DB", "WSH": "#5A1414",
    },
}


# Abbreviations that are also everyday words. These only match when typed in
# capitals, so "no idea" isn't read as a lean on New Orleans.
WORD_ABBRS = {"NO"}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _contains(haystack_norm: str, phrase: str) -> bool:
    needle = _norm(phrase)
    return bool(needle) and re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack_norm) is not None


def names_for(league: League, abbr: str, display_name: str | None = None) -> list[str]:
    """Every name that refers to this team (not including the abbreviation)."""
    names = list(TEAMS.get(league, {}).get(abbr, []))
    if display_name:
        # Fallback for teams missing from the map: "Boston Celtics" -> full, city, nickname.
        parts = display_name.split()
        names += [display_name, parts[-1]]
        if len(parts) > 1:
            names.append(" ".join(parts[:-1]))
    return names


def mentions(text: str, league: League, abbr: str, display_name: str | None = None) -> bool:
    norm = _norm(text)
    if abbr in WORD_ABBRS:
        abbr_hit = re.search(rf"(?<![A-Za-z0-9]){re.escape(abbr)}(?![A-Za-z0-9])", text) is not None
    else:
        abbr_hit = _contains(norm, abbr)
    return abbr_hit or any(_contains(norm, n) for n in names_for(league, abbr, display_name))


def match_lean(text: str | None, game: Game) -> str | None:
    """The one team in this game that the text refers to, or None if it's
    blank, matches neither team, or matches both."""
    if not text or not text.strip():
        return None
    hits = [
        team
        for team, name in ((game.away, game.away_name), (game.home, game.home_name))
        if mentions(text, game.league, team, name)
    ]
    return hits[0] if len(hits) == 1 else None


def all_names(league: League) -> Iterable[str]:
    """Every alias in a league, longest first (used to strip team names out of
    free text before reading numbers, so "76ers by 5" reads as 5)."""
    names = {n for abbr, ns in TEAMS.get(league, {}).items() for n in [abbr, *ns]}
    return sorted(names, key=len, reverse=True)
