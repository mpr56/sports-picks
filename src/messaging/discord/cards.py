"""v3 game cards: Discord Components V2 messages, one container per league.

Each game is a Section (matchup text + a Note button) followed by an action
row with one String Select holding every pick (winner + margin range, or
unsure). Pure functions, no I/O.

A message's layout (cards, their titles and which games they hold) can be
read back from the components Discord sends with an interaction, so any card
message (slate, reminder, /today) can be rebuilt with fresh game state
without knowing which kind it was.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from core.models import Confidence, Game, League, Status
from core.parse import RANGES, range_by_label, range_for
from core.slate import chunk
from core.store import gid_of
from messaging.discord import badges
from messaging.discord.render import (
    LEAGUE_EMOJI,
    RESULT_EMOJI,
    TEXT_PARAGRAPH,
    TEXT_SHORT,
    entry_text,
    fmt_date,
    fmt_dates,
    fmt_num,
    fmt_time,
    text_input,
)

Payload = dict[str, Any]

IS_COMPONENTS_V2 = 1 << 15
MAX_COMPONENTS = 40  # per message, nested ones included
MAX_TEXT = 4000  # all text displays in a message combined
GAMES_PER_CARD = 6  # 3 + 6 games x 5 + 5 separators = 38

ACTION_ROW, BUTTON, STRING_SELECT, SECTION, TEXT, SEPARATOR, CONTAINER = 1, 2, 3, 9, 10, 14, 17
STYLE_SECONDARY = 2

ACCENT = {League.NBA: 0xE8713C, League.NFL: 0x3BA55C}
SHRUG = {"name": "🤷"}
PLACEHOLDER = "Pick winner + margin"


# --- ids ---------------------------------------------------------------------


def select_id(g: Game) -> str:
    return f"pickselect:{g.league}:{g.event_id}"


def note_id(g: Game) -> str:
    return f"note:{g.league}:{g.event_id}"


def team_value(team: str, index: int) -> str:
    return f"t:{team}:{index}"


def unsure_value(team: str | None) -> str:
    return f"u:{team or '-'}"


# --- one game ----------------------------------------------------------------


def is_exact(g: Game) -> bool:
    """A margin typed via Note rather than picked from a range."""
    return g.pick_margin is not None and range_by_label(g.pick_margin_text, g.league) is None


def selected_value(g: Game) -> str | None:
    conf = g.effective_confidence
    if conf == Confidence.UNSURE:
        return unsure_value(g.pick)
    if conf == Confidence.CONFIDENT and g.pick:
        r = range_by_label(g.pick_margin_text, g.league) or range_for(g.pick_margin, g.league)
        return team_value(g.pick, r.index) if r else None
    return None


def select_options(g: Game) -> list[Payload]:
    chosen = selected_value(g)
    opts: list[Payload] = []
    for team in g.teams():
        for r in RANGES[g.league]:
            opt: Payload = {"label": f"{team} by {r.display}", "value": team_value(team, r.index)}
            if e := badges.emoji(g.league, team):
                opt["emoji"] = e
            opts.append(opt)
    for team in g.teams():
        opts.append({"label": f"Not sure, lean {team}", "value": unsure_value(team), "emoji": SHRUG})
    opts.append({"label": "No idea, skip", "value": unsure_value(None), "emoji": SHRUG})
    for opt in opts:
        if opt["value"] == chosen:
            opt["default"] = True
    return opts


def placeholder(g: Game, locked: bool) -> str:
    if g.effective_confidence == Confidence.CONFIDENT and selected_value(g) is None:
        return f"✅ {g.pick}"  # a v1 pick with no margin
    if locked and not g.has_entry:
        return "🔒 no pick"
    return PLACEHOLDER


def matchup_text(g: Game) -> str:
    away = f"{badges.inline(g.league, g.away)}**{g.away}**"
    home = f"{badges.inline(g.league, g.home)}**{g.home}**"
    return f"{away} @ {home}"


def status_text(g: Game, now: datetime) -> str:
    if g.status == Status.VOID:
        return "postponed"
    if g.status == Status.FINAL:
        return f"final {g.away_score}-{g.home_score}"
    if g.status == Status.LIVE or g.start_time <= now:
        return "🔴 live" + (f" {g.away_score}-{g.home_score}" if g.home_score is not None else "")
    return ""


def detail_text(g: Game) -> str:
    """Things the dropdown can't show: an exact margin, the total, a note."""
    parts = []
    if g.pick and is_exact(g):
        parts.append(f"{g.pick} by {fmt_num(g.pick_margin)}")
    if g.pick_total is not None:
        parts.append(f"total {fmt_num(g.pick_total)}")
    if g.pick_note:
        parts.append("📝")
    return " · ".join(parts)


def game_text(g: Game, tz: ZoneInfo, now: datetime) -> str:
    bits = [matchup_text(g), fmt_time(g.start_time, tz), status_text(g, now), detail_text(g)]
    return " · ".join(b for b in bits if b)


def game_components(g: Game, tz: ZoneInfo, now: datetime) -> list[Payload]:
    locked = g.is_locked(now)
    section = {
        "type": SECTION,
        "components": [{"type": TEXT, "content": game_text(g, tz, now)}],
        "accessory": {
            "type": BUTTON,
            "style": STYLE_SECONDARY,
            "label": "Note",
            "emoji": {"name": "📝"},
            "custom_id": note_id(g),
            "disabled": locked,
        },
    }
    select = {
        "type": STRING_SELECT,
        "custom_id": select_id(g),
        "placeholder": placeholder(g, locked),
        "options": select_options(g),
        "min_values": 1,
        "max_values": 1,
        "disabled": locked,
    }
    return [section, {"type": ACTION_ROW, "components": [select]}]


def note_modal(g: Game) -> Payload:
    """Details behind the Note button. Prefilled from whatever is saved; the
    exact margin only when it was typed (a range shows as blank)."""
    exact = g.pick_margin_text if is_exact(g) else None
    example = '"by 6" or "1 score"' if g.league == League.NFL else '"by 6"'
    margin_hint = f"e.g. {example}, overrides the range" if g.pick else "pick a team first"
    return {
        "custom_id": f"notemodal:{g.league}:{g.event_id}",
        "title": f"{g.away} @ {g.home} · details"[:45],
        "components": [
            text_input("margin_text", "Exact margin", TEXT_SHORT, False, margin_hint, exact, 100),
            text_input("total_text", "Total points", TEXT_SHORT, False, "e.g. 224", g.pick_total_text, 50),
            text_input("note_text", "Why?", TEXT_PARAGRAPH, False, "why u like it", g.pick_note, 1000),
        ],
    }


# --- layout ------------------------------------------------------------------


@dataclass(frozen=True)
class GameItem:
    league: str
    event_id: str

    @property
    def gid(self) -> str:
        return gid_of(self.league, self.event_id)


@dataclass(frozen=True)
class TextItem:
    content: str


@dataclass
class Card:
    title: str
    league: League | None = None
    items: list[GameItem | TextItem] = field(default_factory=list)
    show_count: bool = True
    injuries: str | None = None  # custom_id of the header's Injuries button (NBA only)


def item_for(g: Game) -> GameItem:
    return GameItem(str(g.league), g.event_id)


def separator() -> Payload:
    return {"type": SEPARATOR, "divider": True, "spacing": 1}


def header_text(card: Card, games: list[Game]) -> str:
    text = f"### {card.title}"
    if card.show_count:
        picked = sum(g.has_entry for g in games)
        text += f"\n-# {picked} of {len(games)} picked"
    return text


def injuries_id(league: League, games: list[Game], tz: ZoneInfo) -> str | None:
    """The Injuries button for an NBA card: the slate's local date, so the
    report covers every NBA game that day, not just this message's chunk."""
    if league != League.NBA or not games:
        return None
    day = min(g.start_time for g in games).astimezone(tz).date()
    return f"injuries:{league}:{day:%Y%m%d}"


def header(card: Card, games: list[Game]) -> Payload:
    text = {"type": TEXT, "content": header_text(card, games)}
    if not card.injuries:
        return text
    button = {"type": BUTTON, "style": STYLE_SECONDARY, "label": "Injuries", "emoji": {"name": "🩹"},
              "custom_id": card.injuries}
    return {"type": SECTION, "components": [text], "accessory": button}


def container(card: Card, games_by_gid: dict[str, Game], tz: ZoneInfo, now: datetime) -> Payload:
    games = [games_by_gid[i.gid] for i in card.items if isinstance(i, GameItem) and i.gid in games_by_gid]
    children: list[Payload] = [header(card, games)]
    for item in card.items:
        if isinstance(item, GameItem):
            g = games_by_gid.get(item.gid)
            if g is None:
                continue
            children += [separator(), *game_components(g, tz, now)]
        else:
            children += [separator(), {"type": TEXT, "content": item.content}]
    out: Payload = {"type": CONTAINER, "components": children}
    if card.league in ACCENT:
        out["accent_color"] = ACCENT[card.league]
    return out


def build(cards: list[Card], games: Iterable[Game], tz: ZoneInfo, now: datetime) -> Payload:
    by_gid = {g.gid: g for g in games}
    return {"flags": IS_COMPONENTS_V2, "components": [container(c, by_gid, tz, now) for c in cards]}


def count_components(nodes: Any) -> int:
    """Every component in the tree, the way Discord counts toward its 40."""
    if isinstance(nodes, list):
        return sum(count_components(n) for n in nodes)
    if not isinstance(nodes, dict) or "type" not in nodes:
        return 0
    return 1 + count_components(nodes.get("components", [])) + count_components(nodes.get("accessory"))


def _texts(nodes: Any) -> list[str]:
    if isinstance(nodes, list):
        return [t for n in nodes for t in _texts(n)]
    if not isinstance(nodes, dict):
        return []
    own = [nodes["content"]] if nodes.get("type") == TEXT else []
    return own + _texts(nodes.get("components", [])) + _texts(nodes.get("accessory"))


def text_length(payload: Payload) -> int:
    return sum(len(t) for t in _texts(payload.get("components", [])))


def fits(payload: Payload) -> bool:
    return count_components(payload["components"]) <= MAX_COMPONENTS and text_length(payload) <= MAX_TEXT


# --- reading a sent message back -----------------------------------------------


_LEAGUE_BY_ACCENT = {v: k for k, v in ACCENT.items()}


def _parse_game_id(custom_id: str, prefix: str) -> GameItem | None:
    parts = str(custom_id or "").split(":")
    if len(parts) == 3 and parts[0] == prefix and parts[1] and parts[2]:
        return GameItem(parts[1], parts[2])
    return None


def parse_layout(components: list[Payload]) -> list[Card]:
    """The cards in a message we sent, from the components Discord echoes back."""
    cards = []
    for node in components or []:
        if node.get("type") != CONTAINER:
            continue
        children = node.get("components", [])
        # The header is always first: plain text, or a section with the Injuries button.
        head = children[0] if children else {}
        button_id = (head.get("accessory") or {}).get("custom_id", "") if head.get("type") == SECTION else ""
        head_text = head.get("components", [{}])[0] if head.get("type") == SECTION else head
        lines = (head_text or {}).get("content", "").split("\n")
        card = Card(
            title=lines[0].removeprefix("### ").strip(),
            league=_LEAGUE_BY_ACCENT.get(node.get("accent_color")),
            show_count=any(line.endswith(" picked") for line in lines[1:]),
            injuries=button_id if button_id.startswith("injuries:") else None,
        )
        for c in children[1:]:
            if c.get("type") == SECTION:
                item = _parse_game_id((c.get("accessory") or {}).get("custom_id"), "note")
                if item:
                    card.items.append(item)
            elif c.get("type") == TEXT:
                card.items.append(TextItem(c.get("content", "")))
        cards.append(card)
    return cards


def is_card_message(components: list[Payload]) -> bool:
    return any(c.get("type") == CONTAINER for c in components or [])


def game_items(cards: list[Card]) -> list[GameItem]:
    return [i for c in cards for i in c.items if isinstance(i, GameItem)]


# --- messages ----------------------------------------------------------------


def slate_title(league: League, games: list[Game], tz: ZoneInfo) -> str:
    return f"{LEAGUE_EMOJI.get(league, '')} {league} · {fmt_dates(games, tz)}".strip()


def slate_card(league: League, games: list[Game], tz: ZoneInfo, now: datetime) -> Payload:
    """One slate message. Also used to re-sync a slate after a pick elsewhere,
    so the title must only depend on the games in it."""
    games = sorted(games, key=lambda g: g.sk)
    card = Card(slate_title(league, games, tz), league, [item_for(g) for g in games],
                injuries=injuries_id(league, games, tz))
    return build([card], games, tz, now)


def slate_messages(league: League, games: list[Game], tz: ZoneInfo, now: datetime) -> list[tuple[Payload, list[Game]]]:
    return [(slate_card(league, part, tz, now), part) for part in chunk(games, GAMES_PER_CARD)]


def reminder_messages(games: list[Game], tz: ZoneInfo, now: datetime) -> list[tuple[Payload, list[Game]]]:
    out = []
    for league in sorted({g.league for g in games}):
        league_games = sorted((g for g in games if g.league == league), key=lambda g: g.sk)
        for part in chunk(league_games, GAMES_PER_CARD):
            title = f"⏰ {LEAGUE_EMOJI.get(league, '')} {league} · still unpicked"
            card = Card(title, league, [item_for(g) for g in part], injuries=injuries_id(league, part, tz))
            out.append((build([card], part, tz, now), part))
    return out


def today_line(g: Game, tz: ZoneInfo, now: datetime) -> str:
    """A game listed as text in /today (started, or past the dropdown budget)."""
    state = status_text(g, now)
    if g.status == Status.FINAL and g.result in RESULT_EMOJI:
        state += f" {RESULT_EMOJI[g.result]}"
    bits = [f"{g.away} @ {g.home}", fmt_time(g.start_time, tz), state, entry_text(g)]
    return " · ".join(b for b in bits if b)


def _today_cards(games: list[Game], with_select: set[str], tz: ZoneInfo, now: datetime) -> list[Card]:
    cards = []
    for league in sorted({g.league for g in games}):
        lg = sorted((g for g in games if g.league == league), key=lambda g: g.sk)
        card = Card(f"📅 {LEAGUE_EMOJI.get(league, '')} {league} · {fmt_dates(lg, tz)}", league, show_count=False,
                    injuries=injuries_id(league, lg, tz))
        card.items = [item_for(g) for g in lg if g.gid in with_select]
        rest = [today_line(g, tz, now) for g in lg if g.gid not in with_select]
        if rest:
            card.items.append(TextItem("\n".join(rest)))
        cards.append(card)
    return cards


def today_message(games: list[Game], tz: ZoneInfo, now: datetime, title_date: date) -> Payload:
    """Every game in the slate window. Open games get dropdowns, unpicked ones
    first, as many as fit; everything else is listed as text."""
    if not games:
        text = f"### 📅 Slate · {fmt_date(title_date)}\nNo games."
        return {"flags": IS_COMPONENTS_V2, "components": [{"type": CONTAINER, "components": [{"type": TEXT, "content": text}]}]}
    open_games = sorted((g for g in games if not g.is_locked(now)), key=lambda g: (g.has_entry, g.sk))
    for n in range(len(open_games), -1, -1):
        chosen = {g.gid for g in open_games[:n]}
        payload = build(_today_cards(games, chosen, tz, now), games, tz, now)
        if fits(payload):
            return payload
    return payload  # text alone is over the limit; Discord will say so


def rebuild(components: list[Payload], games: Iterable[Game], tz: ZoneInfo, now: datetime) -> Payload:
    """The same message with fresh game state (after a pick)."""
    return build(parse_layout(components), games, tz, now)


# --- injury report ---------------------------------------------------------------

INJURY_LABELS = {"out": "out", "gtd": "game-time call", "day-to-day": "day-to-day", "suspended": "suspended", "other": "other"}


def _injury_name(i: Any) -> str:
    return f"{i.name} ({i.part.lower()})" if i.part else i.name


def team_injury_line(league: League, team: str, injuries: list[Any], cap: int | None = None) -> str:
    """'<badge>**WSH** · out: B. Coulibaly (knee), A. Sarr (ankle) · day-to-day: …'"""
    from core.injuries import BUCKETS

    head = f"{badges.inline(league, team)}**{team}**"
    if not injuries:
        return f"{head} · none listed"
    shown = injuries if cap is None else injuries[:cap]
    parts = []
    for bucket in BUCKETS:
        names = [_injury_name(i) for i in shown if i.bucket == bucket]
        if names:
            parts.append(f"{INJURY_LABELS[bucket]}: {', '.join(names)}")
    if len(shown) < len(injuries):
        parts.append(f"+{len(injuries) - len(shown)} more")
    return f"{head} · " + " · ".join(parts)


def injuries_message(games: list[Game], report: dict[str, list[Any]], tz: ZoneInfo, now: datetime) -> Payload:
    """Both teams' injuries for each NBA game, in start-time order."""
    games = sorted((g for g in games if g.league == League.NBA), key=lambda g: g.sk)
    title = f"### 🩹 NBA injuries · {fmt_dates(games, tz) if games else fmt_date(now.astimezone(tz).date())}"
    title += f"\n-# from ESPN at {fmt_time(now, tz)}"
    if not games:
        children = [{"type": TEXT, "content": title + "\nNo NBA games on this slate."}]
        return {"flags": IS_COMPONENTS_V2, "components": [{"type": CONTAINER, "accent_color": ACCENT[League.NBA], "components": children}]}

    for cap in (None, 8, 5, 3, 1):  # trim long lists until it fits Discord's text limit
        children: list[Payload] = [{"type": TEXT, "content": title}]
        for g in games:
            block = [f"{g.away} @ {g.home} · {fmt_time(g.start_time, tz)}"]
            block += [f"{team_injury_line(g.league, t, report.get(t, []), cap)}" for t in g.teams()]
            children += [separator(), {"type": TEXT, "content": "\n".join(block)}]
        payload = {"flags": IS_COMPONENTS_V2,
                   "components": [{"type": CONTAINER, "accent_color": ACCENT[League.NBA], "components": children}]}
        if fits(payload):
            return payload
    return payload


# --- plain text (console / dry runs) --------------------------------------------


def to_text(payload: Payload) -> str:
    lines: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n)
            return
        if not isinstance(node, dict):
            return
        kind = node.get("type")
        if kind == TEXT:
            lines.append(node["content"])
        elif kind == SEPARATOR:
            lines.append("-" * 24)
        elif kind == STRING_SELECT:
            chosen = next((o["label"] for o in node.get("options", []) if o.get("default")), None)
            off = " (off)" if node.get("disabled") else ""
            lines.append(f"  [▾ {chosen or node.get('placeholder', '')}{off}]")
        elif kind == SECTION:
            walk(node.get("components", []))
            acc = node.get("accessory") or {}
            if acc.get("type") == BUTTON:
                lines[-1] += f"  [{acc.get('label')}{' (off)' if acc.get('disabled') else ''}]"
            return
        walk(node.get("components", []))

    walk(payload.get("components", []))
    return "\n".join(lines)
