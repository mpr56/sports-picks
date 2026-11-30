"""Builds Discord message payloads. Pure functions, no I/O.

Message text is static (the game list). Button state lives in the components,
so a pick only ever needs a components-only edit.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from core.models import Game, League, Record, Result, Stats, Status
from core.slate import chunk

MAX_ROWS = 5
MAX_CONTENT = 2000

STYLE_PRIMARY, STYLE_SECONDARY, STYLE_SUCCESS = 1, 2, 3
FLAG_EPHEMERAL = 1 << 6

LEAGUE_EMOJI = {League.NBA: "🏀", League.NFL: "🏈"}
RESULT_EMOJI = {Result.WIN: "✅", Result.LOSS: "❌", Result.PUSH: "🟰", Result.VOID: "🚫"}

Payload = dict[str, Any]


# --- formatting helpers ----------------------------------------------------


def fmt_time(dt: datetime, tz: ZoneInfo) -> str:
    local = dt.astimezone(tz)
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d}{'am' if local.hour < 12 else 'pm'}"


def fmt_date(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def fmt_dates(games: list[Game], tz: ZoneInfo) -> str:
    days = sorted({g.start_time.astimezone(tz).date() for g in games})
    if not days:
        return ""
    if len(days) == 1:
        return fmt_date(days[0])
    return f"{fmt_date(days[0])} – {fmt_date(days[-1])}"


def fmt_record(r: Record, decimals: int = 1) -> str:
    base = f"{r.wins}-{r.losses}"
    return f"{base} ({r.hit_rate * 100:.{decimals}f}%)" if r.hit_rate is not None else base


def matchup(g: Game) -> str:
    return f"{g.away} @ {g.home}"


def game_line(g: Game, tz: ZoneInfo) -> str:
    return f"{matchup(g)} · {fmt_time(g.start_time, tz)}"


def split_content(text: str, limit: int = MAX_CONTENT) -> list[str]:
    """Split on line boundaries so no message exceeds Discord's limit."""
    out, cur = [], ""
    for line in text.split("\n"):
        candidate = f"{cur}\n{line}" if cur else line
        if len(candidate) > limit and cur:
            out.append(cur)
            cur = line
        else:
            cur = candidate
    if cur:
        out.append(cur)
    return out


# --- buttons ---------------------------------------------------------------


def custom_id(g: Game, team: str) -> str:
    return f"pick:{g.league}:{g.event_id}:{team}"


def game_row(g: Game, now: datetime) -> Payload:
    locked = g.is_locked(now)
    buttons = []
    for team in g.teams():
        if g.pick == team:
            style, label = STYLE_SUCCESS, f"{team} ✓"
        elif g.pick is None and not locked:
            style, label = STYLE_PRIMARY, team
        else:
            style, label = STYLE_SECONDARY, team
        buttons.append(
            {
                "type": 2,
                "style": style,
                "label": label,
                "custom_id": custom_id(g, team),
                "disabled": locked,
            }
        )
    return {"type": 1, "components": buttons}


def components(games: list[Game], now: datetime) -> list[Payload]:
    if len(games) > MAX_ROWS:
        raise ValueError(f"at most {MAX_ROWS} games per message, got {len(games)}")
    return [game_row(g, now) for g in games]


def game_ids_in_components(rows: list[Payload]) -> list[tuple[str, str]]:
    """(league, event_id) for each game row in an existing message, in order."""
    seen: list[tuple[str, str]] = []
    for row in rows or []:
        for comp in row.get("components", []):
            parts = str(comp.get("custom_id", "")).split(":")
            if len(parts) == 4 and parts[0] == "pick":
                key = (parts[1], parts[2])
                if key not in seen:
                    seen.append(key)
    return seen


# --- messages --------------------------------------------------------------


def slate_messages(league: League, games: list[Game], tz: ZoneInfo, now: datetime) -> list[tuple[Payload, list[Game]]]:
    chunks = chunk(games, MAX_ROWS)
    out = []
    for i, part in enumerate(chunks, 1):
        header = f"{LEAGUE_EMOJI.get(league, '')} {league} · {fmt_dates(part, tz)}".strip()
        if len(chunks) > 1:
            header += f"\n{i}/{len(chunks)}"
        body = "\n".join(game_line(g, tz) for g in part)
        out.append(({"content": f"{header}\n\n{body}", "components": components(part, now)}, part))
    return out


def reminder_messages(games: list[Game], tz: ZoneInfo, now: datetime) -> list[tuple[Payload, list[Game]]]:
    n = len(games)
    out = []
    chunks = chunk(games, MAX_ROWS)
    for i, part in enumerate(chunks):
        lines = [f"{LEAGUE_EMOJI.get(g.league, '')} {game_line(g, tz)}".strip() for g in part]
        if i == 0:
            header = f"⏰ {n} game{'s' if n != 1 else ''} still unpicked"
            content = header + "\n" + "\n".join(lines)
        else:
            content = "\n".join(lines)
        out.append(({"content": content, "components": components(part, now)}, part))
    return out


def result_line(g: Game) -> str:
    emoji = RESULT_EMOJI.get(g.result, "•")
    if g.result == Result.VOID:
        return f"{emoji} {matchup(g)} · void (had {g.pick})"
    mine = g.pick or g.home
    theirs = g.opponent(mine)
    line = f"{emoji} {mine} {g.score_for(mine)} - {g.score_for(theirs)} {theirs} (had {g.pick})"
    return line + " · push" if g.result == Result.PUSH else line


def stats_footer(stats: Stats) -> str:
    leagues = " · ".join(f"{lg} {r.wins}-{r.losses}" for lg, r in stats.by_league.items())
    lines = [f"Overall: {fmt_record(stats.overall)}"]
    if leagues:
        lines.append(leagues)
    last7 = f"Last 7 days: {stats.last_7_days.wins}-{stats.last_7_days.losses}"
    lines.append(f"{last7} · Streak: {stats.streak}" if stats.streak else last7)
    return "\n".join(lines)


def results_messages(graded: list[Game], stats: Stats, tz: ZoneInfo) -> list[Payload]:
    graded = sorted(graded, key=lambda g: g.sk)
    shown = [g for g in graded if g.pick is not None]
    day = Record(
        wins=sum(g.result == Result.WIN for g in shown),
        losses=sum(g.result == Result.LOSS for g in shown),
    )
    header = f"📊 Results · {fmt_dates(graded, tz)}: {day.wins}/{day.decided}"
    if day.hit_rate is not None:
        header += f" ({day.hit_rate * 100:.0f}%)"
    lines = [header, *(result_line(g) for g in shown)]
    no_picks = sum(g.pick is None for g in graded)
    if no_picks:
        lines.append(f"➖ {no_picks} no pick{'s' if no_picks != 1 else ''}")
    text = "\n".join(lines) + "\n\n" + stats_footer(stats)
    return [{"content": part} for part in split_content(text)]


def stats_text(stats: Stats) -> str:
    leagues = " · ".join(f"{lg} {fmt_record(r)}" for lg, r in stats.by_league.items())
    lines = ["📈 **Record**", f"Overall: {fmt_record(stats.overall)}"]
    if leagues:
        lines.append(leagues)
    lines.append(f"Last 7 days: {fmt_record(stats.last_7_days)}")
    lines.append(f"Streak: {stats.streak or '—'}")
    lines.append(f"Pushes {stats.pushes} · Voids {stats.voids} · No picks {stats.no_picks}")
    return "\n".join(lines)


def today_line(g: Game, tz: ZoneInfo, now: datetime) -> str:
    base = f"{LEAGUE_EMOJI.get(g.league, '')} {game_line(g, tz)}".strip()
    if g.status == Status.VOID:
        state = "🚫 void"
    elif g.status == Status.FINAL:
        state = f"final {g.away_score}-{g.home_score}"
        if g.result in RESULT_EMOJI:
            state += f" {RESULT_EMOJI[g.result]}"
    elif g.status == Status.LIVE or g.start_time <= now:
        state = "🔴 live" + (f" {g.away_score}-{g.home_score}" if g.home_score is not None else "")
    else:
        state = ""
    pick = f"picked {g.pick}" if g.pick else "not picked"
    return " · ".join(x for x in (base, state, pick) if x)


def today_message(games: list[Game], tz: ZoneInfo, now: datetime, title_date: date) -> Payload:
    if not games:
        return {"content": f"📅 Slate · {fmt_date(title_date)}\nNo games."}
    open_games = [g for g in games if not g.is_locked(now)]
    # Unpicked first if there are more open games than button rows.
    with_buttons = sorted(sorted(open_games, key=lambda g: (g.pick is not None, g.sk))[:MAX_ROWS], key=lambda g: g.sk)
    lines = [f"📅 Slate · {fmt_dates(games, tz)}", *(today_line(g, tz, now) for g in games)]
    if len(open_games) > MAX_ROWS:
        lines.append(f"_Buttons shown for {MAX_ROWS} of {len(open_games)} open games._")
    content = split_content("\n".join(lines))[0]
    return {"content": content, "components": components(with_buttons, now)}
