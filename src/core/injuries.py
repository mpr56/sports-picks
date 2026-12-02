"""NBA injury report from ESPN's (unofficial) injuries endpoint.

One call returns every team's list; teams with nobody injured are simply
absent. Only fetched on demand (the Injuries button or /injuries), never on a
schedule. NFL is left out on purpose: its lists are far too long for a DM.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import httpx

URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"

# Buckets, in the order they're shown. "gtd" = ESPN lists the player as out
# but flags a game-time decision.
OUT, GTD, DAY_TO_DAY, SUSPENDED, OTHER = "out", "gtd", "day-to-day", "suspended", "other"
BUCKETS = (OUT, GTD, DAY_TO_DAY, SUSPENDED, OTHER)


@dataclass(frozen=True)
class Injury:
    team: str  # ESPN abbreviation, same keys as core/teams.py
    name: str  # "J. Landale"
    position: str | None
    status: str  # ESPN's text: "Out", "Day-To-Day", "Suspension"
    part: str | None  # "Toe", "Knee", "Illness"
    gtd: bool = False
    return_date: str | None = None  # ISO date, ESPN's estimate

    @property
    def bucket(self) -> str:
        if self.gtd:
            return GTD
        status = self.status.lower()
        if status == "out":
            return OUT
        if status == "day-to-day":
            return DAY_TO_DAY
        if status.startswith("suspen"):
            return SUSPENDED
        return OTHER


Report = dict[str, list[Injury]]  # team abbreviation -> injuries


def parse_injuries(payload: dict[str, Any]) -> Report:
    report: Report = {}
    for team in payload.get("injuries") or []:
        for raw in team.get("injuries") or []:
            athlete = raw.get("athlete") or {}
            abbr = (athlete.get("team") or {}).get("abbreviation")
            name = athlete.get("shortName") or athlete.get("displayName")
            if not abbr or not name:
                continue
            details = raw.get("details") or {}
            fantasy = (details.get("fantasyStatus") or {}).get("abbreviation")
            report.setdefault(abbr, []).append(
                Injury(
                    team=abbr,
                    name=name,
                    position=(athlete.get("position") or {}).get("abbreviation"),
                    status=raw.get("status") or "",
                    part=details.get("type"),
                    gtd=fantasy == "GTD",
                    return_date=details.get("returnDate"),
                )
            )
    return report


Fetcher = Callable[[], dict[str, Any]]


def http_fetcher(client: httpx.Client | None = None, timeout: float = 2.0) -> Fetcher:
    # httpx's default User-Agent: ESPN returns 403 to agents containing "bot".
    http = client or httpx.Client(timeout=timeout)

    def fetch() -> dict[str, Any]:
        resp = http.get(URL)
        resp.raise_for_status()
        return resp.json()

    return fetch
