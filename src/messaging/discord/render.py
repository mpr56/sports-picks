"""Builds Discord message payloads. Pure functions, no I/O.

Message text is static (the game list). Button state lives in the components,
so a pick only ever needs a components-only edit.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from core import grading
from core.models import Confidence, Game, League, Record, Result, Status
from core.stats import CLOSE_MARGIN, Summary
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


def unsure_id(g: Game) -> str:
    return f"unsure:{g.league}:{g.event_id}"


def fmt_num(n: float | int | None) -> str:
    if n is None:
        return ""
    return str(int(n)) if float(n).is_integer() else f"{n:g}"


def _button(style: int, label: str, cid: str, disabled: bool) -> Payload:
    return {"type": 2, "style": style, "label": label[:80], "custom_id": cid, "disabled": disabled}


def game_row(g: Game, now: datetime) -> Payload:
    """[ away ] [ home ] [ 🤷 unsure ], reflecting whatever is saved."""
    locked = g.is_locked(now)
    conf = g.effective_confidence
    buttons = []
    for team in g.teams():
        if conf == Confidence.CONFIDENT and g.pick == team:
            label = f"✅ {team} by {fmt_num(g.pick_margin)}" if g.pick_margin is not None else f"✅ {team}"
            buttons.append(_button(STYLE_SUCCESS, label, custom_id(g, team), locked))
        elif conf == Confidence.CONFIDENT or locked:
            buttons.append(_button(STYLE_SECONDARY, team, custom_id(g, team), locked))
        else:
            buttons.append(_button(STYLE_PRIMARY, team, custom_id(g, team), locked))
    if conf == Confidence.UNSURE:
        unsure_label = f"🤷 leaning {g.pick}" if g.pick else "🤷 no idea"
    else:
        unsure_label = "🤷 unsure"
    buttons.append(_button(STYLE_SECONDARY, unsure_label, unsure_id(g), locked))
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
            if (parts[0] == "pick" and len(parts) == 4) or (parts[0] == "unsure" and len(parts) == 3):
                key = (parts[1], parts[2])
                if key not in seen:
                    seen.append(key)
    return seen


# --- modals ----------------------------------------------------------------

TEXT_SHORT, TEXT_PARAGRAPH = 1, 2


def text_input(
    cid: str, label: str, style: int, required: bool, placeholder: str, value: str | None, max_length: int
) -> Payload:
    field: Payload = {
        "type": 4,
        "custom_id": cid,
        "label": label,
        "style": style,
        "required": required,
        "placeholder": placeholder[:100],
        "max_length": max_length,
    }
    if value:
        field["value"] = value[:max_length]
    return {"type": 1, "components": [field]}


def pick_modal(g: Game, team: str) -> Payload:
    """Confident pick on `team`. Prefilled from whatever is saved."""
    return {
        "custom_id": f"pickmodal:{g.league}:{g.event_id}:{team}",
        "title": f"{team} to beat {g.opponent(team)}"[:45],
        "components": [
            text_input("margin_text", "How close?", TEXT_SHORT, True,
                       'e.g. "by 6" or "tight one, like 3"', g.pick_margin_text, 100),
            text_input("total_text", "Total points", TEXT_SHORT, False, "e.g. 224", g.pick_total_text, 50),
            text_input("note_text", "Why?", TEXT_PARAGRAPH, False, "why u like it", g.pick_note, 1000),
        ],
    }


def unsure_modal(g: Game) -> Payload:
    lean = g.lean_text or g.pick
    return {
        "custom_id": f"unsuremodal:{g.league}:{g.event_id}",
        "title": f"{matchup(g)} · not sure"[:45],
        "components": [
            text_input("lean_text", "Leaning?", TEXT_SHORT, False,
                       f"{g.away} or {g.home}, or leave blank", lean, 50),
            text_input("margin_text", "How close?", TEXT_SHORT, False, 'e.g. "by 2"', g.pick_margin_text, 100),
            text_input("total_text", "Total points", TEXT_SHORT, False, "e.g. 224", g.pick_total_text, 50),
            text_input("note_text", "What's making it hard?", TEXT_PARAGRAPH, False,
                       "injuries, back to back, etc", g.pick_note, 1000),
        ],
    }


def entry_text(g: Game) -> str:
    conf = g.effective_confidence
    if conf == Confidence.CONFIDENT:
        return f"picked {g.pick}" + (f" by {fmt_num(g.pick_margin)}" if g.pick_margin is not None else "")
    if conf == Confidence.UNSURE:
        return f"🤷 leaning {g.pick}" if g.pick else "🤷 no idea"
    return "not picked"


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


NOTE_PREVIEW = 200


def quote(note: str) -> str:
    note = " ".join(note.split())
    return f'"{note[:NOTE_PREVIEW]}…"' if len(note) > NOTE_PREVIEW else f'"{note}"'


def outcome(g: Game) -> str:
    """'won by 8' / 'lost by 2' / 'tied', from the picked (or leaned) team's side."""
    m = grading.margin_for(g, g.pick) if g.pick else None
    if m is None:
        return ""
    if m == 0:
        return "tied"
    return f"won by {abs(m)}" if m > 0 else f"lost by {abs(m)}"


def had(g: Game) -> str:
    return f"{g.pick} by {fmt_num(g.pick_margin)}" if g.pick_margin is not None else f"{g.pick}"


def result_line(g: Game) -> list[str]:
    """One graded game in the results recap (plus the note on misses)."""
    unsure = g.effective_confidence == Confidence.UNSURE
    emoji = RESULT_EMOJI.get(g.result, "•")
    if g.result == Result.VOID:
        return [f"🚫 {matchup(g)} · void" + (f" (had {g.pick})" if g.pick else "")]
    if unsure:
        return [f"🤷{emoji} leaned {had(g)} · {outcome(g)}"]
    mine, theirs = g.pick, g.opponent(g.pick)
    line = f"{emoji} {mine} {g.score_for(mine)}-{g.score_for(theirs)} {theirs} · had {had(g)}"
    if g.result != Result.LOSS and g.abs_margin_error is not None:
        line += f" (off by {fmt_num(g.abs_margin_error)})"
    lines = [line]
    if g.result == Result.LOSS and g.pick_note:
        lines.append(f"   u said: {quote(g.pick_note)}")
    return lines


def season_footer(s: Summary) -> str:
    parts = [f"season: {fmt_record(s.winners)}"]
    if s.unsure_leans.decided:
        parts.append(f"unsure leans {s.unsure_leans.wins}-{s.unsure_leans.losses}")
    if s.margins:
        misses = " / ".join(f"{str(lg).lower()} {m.mae:.1f}" for lg, m in s.margins.items())
        parts.append(f"avg margin miss {misses}")
    return " · ".join(parts)


def results_messages(graded: list[Game], summary: Summary, tz: ZoneInfo) -> list[Payload]:
    graded = sorted(graded, key=lambda g: g.sk)
    confident = [g for g in graded if g.pick and g.effective_confidence == Confidence.CONFIDENT]
    day = Record(
        wins=sum(g.result == Result.WIN for g in confident),
        losses=sum(g.result == Result.LOSS for g in confident),
    )
    header = f"📊 results · {fmt_dates(graded, tz).lower()}: {day.wins}/{day.decided}"
    if day.hit_rate is not None:
        header += f" ({day.hit_rate * 100:.0f}%)"
    lines = [header]
    # Confident picks first, then unsure leans, each in start-time order.
    shown = [g for g in graded if g.pick is not None and g.result != Result.UNSURE_SKIP]
    for g in sorted(shown, key=lambda g: g.effective_confidence == Confidence.UNSURE):
        lines.extend(result_line(g))
    skipped = sum(g.result == Result.UNSURE_SKIP for g in graded)
    if skipped:
        lines.append(f"🤷 skipped {skipped}")
    no_picks = sum(not g.has_entry for g in graded)
    if no_picks:
        lines.append(f"➖ {no_picks} no pick{'s' if no_picks != 1 else ''}")
    text = "\n".join(lines) + "\n\n" + season_footer(summary)
    return [{"content": part} for part in split_content(text)]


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
    return " · ".join(x for x in (base, state, entry_text(g)) if x)


def today_message(games: list[Game], tz: ZoneInfo, now: datetime, title_date: date) -> Payload:
    if not games:
        return {"content": f"📅 Slate · {fmt_date(title_date)}\nNo games."}
    open_games = [g for g in games if not g.is_locked(now)]
    # Unpicked first if there are more open games than button rows.
    with_buttons = sorted(sorted(open_games, key=lambda g: (g.has_entry, g.sk))[:MAX_ROWS], key=lambda g: g.sk)
    lines = [f"📅 Slate · {fmt_dates(games, tz)}", *(today_line(g, tz, now) for g in games)]
    if len(open_games) > MAX_ROWS:
        lines.append(f"_Buttons shown for {MAX_ROWS} of {len(open_games)} open games._")
    content = split_content("\n".join(lines))[0]
    return {"content": content, "components": components(with_buttons, now)}


# --- /stats and /history -------------------------------------------------------

PERIOD_LABELS = {"7d": "last 7 days", "30d": "last 30 days", "season": "season", "all": "all time"}


def pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.0f}%"


def signed(x: float) -> str:
    return f"{x:+.1f}"


def _bias_phrase(bias: float, low: str, high: str) -> str:
    if abs(bias) < 0.5:
        return "no real lean"
    return high.format(n=round(abs(bias))) if bias > 0 else low.format(n=round(abs(bias)))


def summary_text(s: Summary, leagues: list[League]) -> str:
    scope = [s.league] if s.league else leagues
    lines = [f"📈 stats · {PERIOD_LABELS.get(s.period, s.period)} · {' + '.join(str(lg).lower() for lg in scope)}"]
    if not s.winners.decided and not s.unsure_leans.decided and not s.unsure_skipped:
        return lines[0] + "\nno graded picks yet"

    lines.append(f"winners: {fmt_record(s.winners)}")
    if s.unsure_leans.decided or s.unsure_skipped:
        lean = fmt_record(s.unsure_leans) if s.unsure_leans.decided else "none yet"
        lines.append(f"unsure leans: {lean} · {s.unsure_skipped} skipped")
    if s.unsure_rate is not None:
        lines.append(f"unsure rate: {pct(s.unsure_rate)} of games")

    if s.margins:
        lines += ["", "margins"]
        for lg, m in s.margins.items():
            within = " · ".join(f"within {x}: {pct(share)}" for x, share in m.within.items())
            lines.append(f"{str(lg).lower()}: avg off by {m.mae:.1f} · {within}")
        if len(s.margins) == 1:
            bias = next(iter(s.margins.values())).bias
            phrase = _bias_phrase(bias, "u underrate ur pick by ~{n} pts", "u overrate ur pick by ~{n} pts")
            lines.append(f"bias: {signed(bias)} ({phrase})")
        else:
            per = " · ".join(f"{str(lg).lower()} {signed(m.bias)}" for lg, m in s.margins.items())
            lines.append(f"bias: {per} (+ = u overrate ur pick)")

    extra = []
    if s.close.decided or s.blowout.decided:
        close_at = " / ".join(f"{CLOSE_MARGIN[lg]}" + (f" {str(lg).lower()}" if len(scope) > 1 else "") for lg in scope)
        extra.append(f"close games (pred <= {close_at}): {pct(s.close.hit_rate)} · blowouts: {pct(s.blowout.hit_rate)}")
    for lg, t in s.totals.items():
        label = "totals" if len(s.totals) == 1 else f"totals {str(lg).lower()}"
        phrase = _bias_phrase(t.bias, "u guess low", "u guess high")
        extra.append(f"{label}: avg off by {t.mae:.1f} ({t.n} games) · bias {signed(t.bias)} ({phrase})")
    if s.with_note.decided or s.without_note.decided:
        extra.append(f"with a reason: {pct(s.with_note.hit_rate)} · without: {pct(s.without_note.hit_rate)}")
    if extra:
        lines += ["", *extra]
    return "\n".join(lines)


def history_lines(g: Game) -> list[str]:
    if g.result == Result.VOID:
        return [f"🚫 {matchup(g)} · void" + (f" (had {g.pick})" if g.pick else "")]
    if g.result == Result.UNSURE_SKIP:
        lines = [f"🤷 {matchup(g)} · skipped"]
    elif g.effective_confidence == Confidence.UNSURE:
        lines = [f"🤷{RESULT_EMOJI.get(g.result, '•')} leaned {had(g)} · {outcome(g)}"]
    else:
        line = f"{RESULT_EMOJI.get(g.result, '•')} {had(g)} · {outcome(g)}"
        if g.abs_margin_error is not None:
            line += f" (off by {fmt_num(g.abs_margin_error)})"
        lines = [line]
    if g.pick_note:
        lines.append(f"   {quote(g.pick_note)}")
    return lines


def history_text(games: list[Game], filter: str = "all") -> str:
    suffix = "" if filter == "all" else f" · {filter}"
    if not games:
        return {"misses": "🗒 no misses yet", "unsure": "🗒 no unsure picks yet"}.get(filter, "🗒 no graded picks yet")
    header = f"🗒 last {len(games)}{suffix}"
    out = header
    shown = 0
    for g in games:
        block = "\n".join(history_lines(g))
        if len(out) + 1 + len(block) > MAX_CONTENT - 40:
            break
        out += "\n" + block
        shown += 1
    if shown < len(games):
        out = out.replace(header, f"🗒 last {shown}{suffix}", 1) + f"\n_(trimmed to fit, {len(games) - shown} more)_"
    return out
