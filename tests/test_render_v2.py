from datetime import timedelta

from core.models import Confidence, League
from messaging.discord import render
from tests.conftest import NOW, make_game

C, U = Confidence.CONFIDENT, Confidence.UNSURE
LATER = NOW + timedelta(hours=4)


def labels(g, now=NOW):
    return [b["label"] for b in render.game_row(g, now)["components"]]


def styles(g, now=NOW):
    return [b["style"] for b in render.game_row(g, now)["components"]]


def test_untouched_row():
    g = make_game(LATER)
    assert labels(g) == ["LAL", "BOS", "🤷 unsure"]
    assert styles(g) == [render.STYLE_PRIMARY, render.STYLE_PRIMARY, render.STYLE_SECONDARY]


def test_confident_pick_with_margin():
    g = make_game(LATER, pick="BOS", confidence=C, pick_margin=6)
    assert labels(g) == ["LAL", "✅ BOS by 6", "🤷 unsure"]
    assert styles(g) == [render.STYLE_SECONDARY, render.STYLE_SUCCESS, render.STYLE_SECONDARY]


def test_confident_pick_decimal_margin_and_none():
    assert labels(make_game(LATER, pick="LAL", confidence=C, pick_margin=6.5))[0] == "✅ LAL by 6.5"
    assert labels(make_game(LATER, pick="LAL", confidence=C))[0] == "✅ LAL"


def test_unsure_with_and_without_lean():
    lean = make_game(LATER, pick="BOS", confidence=U)
    assert labels(lean) == ["LAL", "BOS", "🤷 leaning BOS"]
    assert styles(lean)[:2] == [render.STYLE_PRIMARY, render.STYLE_PRIMARY]
    assert labels(make_game(LATER, confidence=U)) == ["LAL", "BOS", "🤷 no idea"]


def test_started_game_all_disabled():
    g = make_game(NOW - timedelta(minutes=1), pick="BOS", confidence=C)
    assert all(b["disabled"] for b in render.game_row(g, NOW)["components"])
    untouched = make_game(NOW - timedelta(minutes=1))
    assert all(b["disabled"] for b in render.game_row(untouched, NOW)["components"])
    assert all(s == render.STYLE_SECONDARY for s in styles(untouched))


def test_game_ids_include_unsure_only_rows():
    a, b = make_game(LATER), make_game(LATER, league=League.NFL)
    rows = render.components([a, b], NOW)
    rows[1]["components"] = rows[1]["components"][2:]  # only the 🤷 button left
    assert render.game_ids_in_components(rows) == [("NBA", a.event_id), ("NFL", b.event_id)]


def field(modal, cid):
    for row in modal["components"]:
        for f in row["components"]:
            if f["custom_id"] == cid:
                return f
    raise KeyError(cid)


def test_pick_modal_shape():
    g = make_game(LATER)
    m = render.pick_modal(g, "BOS")
    assert m["custom_id"] == f"pickmodal:NBA:{g.event_id}:BOS"
    assert m["title"] == "BOS to beat LAL"
    margin = field(m, "margin_text")
    assert margin["required"] is True and margin["style"] == render.TEXT_SHORT
    assert margin["label"] == "How close?"
    assert field(m, "total_text")["required"] is False
    note = field(m, "note_text")
    assert note["style"] == render.TEXT_PARAGRAPH and note["placeholder"] == "why u like it"
    assert all("value" not in field(m, c) for c in ("margin_text", "total_text", "note_text"))
    assert all(len(row["components"]) == 1 for row in m["components"])


def test_pick_modal_prefills_saved_values():
    g = make_game(
        LATER, pick="BOS", confidence=C, pick_margin_text="by 6", pick_total_text="224", pick_note="tatum back"
    )
    m = render.pick_modal(g, "LAL")
    assert m["title"] == "LAL to beat BOS"
    assert field(m, "margin_text")["value"] == "by 6"
    assert field(m, "total_text")["value"] == "224"
    assert field(m, "note_text")["value"] == "tatum back"


def test_unsure_modal_shape_and_prefill():
    g = make_game(LATER)
    m = render.unsure_modal(g)
    assert m["custom_id"] == f"unsuremodal:NBA:{g.event_id}"
    assert m["title"] == "LAL @ BOS · not sure"
    assert all(not field(m, c)["required"] for c in ("lean_text", "margin_text", "total_text", "note_text"))
    assert field(m, "lean_text")["placeholder"] == "LAL or BOS, or leave blank"
    assert field(m, "note_text")["label"] == "What's making it hard?"

    saved = make_game(LATER, pick="BOS", confidence=U, lean_text="celtics")
    assert field(render.unsure_modal(saved), "lean_text")["value"] == "celtics"


def test_modal_title_fits_discord_limit():
    g = make_game(LATER, home="UTAH", away="WSH")
    assert len(render.pick_modal(g, "UTAH")["title"]) <= 45
    assert len(render.unsure_modal(g)["title"]) <= 45


def test_entry_text():
    assert render.entry_text(make_game(pick="BOS", confidence=C, pick_margin=6)) == "picked BOS by 6"
    assert render.entry_text(make_game(pick="BOS")) == "picked BOS"  # v1 pick
    assert render.entry_text(make_game(pick="BOS", confidence=U)) == "🤷 leaning BOS"
    assert render.entry_text(make_game(confidence=U)) == "🤷 no idea"
    assert render.entry_text(make_game()) == "not picked"


# --- results recap ------------------------------------------------------------

from datetime import datetime, timezone  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

from core import grading  # noqa: E402
from core.models import Record, Status  # noqa: E402
from core.stats import MarginStats, Summary  # noqa: E402
from tests.conftest import final  # noqa: E402

SYD = ZoneInfo("Australia/Sydney")
MON = datetime(2026, 11, 30, 0, 30, tzinfo=timezone.utc)  # Mon 30 Nov in Sydney


def played(home, away, hs, as_, pick=None, margin=None, note=None, confidence=C, league=League.NBA):
    g = make_game(MON, league=league, home=home, away=away, pick=pick, pick_margin=margin, pick_note=note,
                  confidence=confidence if (pick or confidence == U) else None)
    return grading.apply(final(g, hs, as_))


def season(**kw):
    base = dict(
        league=None, period="season", confidence="confident",
        winners=Record(41, 29), unsure_leans=Record(7, 9), unsure_skipped=12, unsure_rate=0.18,
        margins={League.NBA: MarginStats(50, 8.4, 2.3, {}), League.NFL: MarginStats(10, 7.1, -1, {})},
    )
    base.update(kw)
    return Summary(**base)


def test_results_message_matches_brief():
    games = [
        played("BOS", "LAL", 112, 104, pick="BOS", margin=6),
        played("PHX", "DEN", 115, 120, pick="DEN", margin=4),
        played("NY", "MIA", 101, 98, pick="MIA", margin=3, note="heat defence too good"),
        played("BUF", "KC", 20, 27, pick="KC", margin=3, league=League.NFL),
        played("SAC", "NO", 110, 107, pick="SAC", confidence=U),
        played("GS", "LAL", 100, 90, confidence=U),
        played("CHA", "WSH", 100, 90),
    ]
    [payload] = render.results_messages(games, season(), SYD)
    assert payload["content"] == "\n".join([
        "📊 results · mon 30 nov: 3/4 (75%)",
        "✅ BOS 112-104 LAL · had BOS by 6 (off by 2)",
        "✅ DEN 120-115 PHX · had DEN by 4 (off by 1)",
        "❌ MIA 98-101 NY · had MIA by 3",
        '   u said: "heat defence too good"',
        "✅ KC 27-20 BUF · had KC by 3 (off by 4)",
        "🤷✅ leaned SAC · won by 3",
        "🤷 skipped 1",
        "➖ 1 no pick",
        "",
        "season: 41-29 (58.6%) · unsure leans 7-9 · avg margin miss nba 8.4 / nfl 7.1",
    ])


def test_results_push_void_and_losses_without_notes():
    tie = played("BUF", "KC", 20, 20, pick="KC", margin=3, league=League.NFL)
    void = make_game(MON, pick="LAL", confidence=C, status=Status.VOID)
    grading.apply(void)
    loss = played("BOS", "LAL", 110, 100, pick="LAL")
    lean_loss = played("BOS", "LAL", 110, 100, pick="LAL", margin=2, confidence=U)
    [payload] = render.results_messages([tie, void, loss, lean_loss], season(margins={}, unsure_leans=Record()), SYD)
    lines = payload["content"].split("\n")
    assert lines[0] == "📊 results · mon 30 nov: 0/1 (0%)"
    assert "🟰 KC 20-20 BUF · had KC by 3 (off by 3)" in lines
    assert "🚫 LAL @ BOS · void (had LAL)" in lines
    assert "❌ LAL 100-110 BOS · had LAL" in lines
    assert "🤷❌ leaned LAL by 2 · lost by 10" in lines
    assert not any("u said" in x for x in lines)
    assert lines[-1] == "season: 41-29 (58.6%)"


def test_long_note_is_trimmed():
    g = played("BOS", "LAL", 100, 110, pick="BOS", note="x" * 500)
    [payload] = render.results_messages([g], season(), SYD)
    assert '"' + "x" * 200 + '…"' in payload["content"]


def test_v1_pick_shows_as_confident():
    g = played("BOS", "LAL", 112, 104, pick="BOS")
    g.confidence = None
    assert render.result_line(g) == ["✅ BOS 112-104 LAL · had BOS"]


def test_outcome_text():
    assert render.outcome(played("BOS", "LAL", 112, 104, pick="LAL")) == "lost by 8"
    assert render.outcome(played("BOS", "LAL", 112, 104, pick="BOS")) == "won by 8"
    assert render.outcome(played("BOS", "LAL", 100, 100, pick="BOS")) == "tied"


# --- /stats and /history text ---------------------------------------------------

from core.stats import TotalStats, history  # noqa: E402


def test_summary_text_matches_brief_shape():
    s = season(
        margins={
            League.NBA: MarginStats(50, 8.4, 2.3, {3: 0.2, 5: 0.38, 10: 0.66}),
            League.NFL: MarginStats(10, 7.1, -0.4, {3: 0.29, 8: 0.52, 16: 0.8}),
        },
        totals={League.NBA: TotalStats(32, 11.2, -3.1)},
        close=Record(51, 49),
        blowout=Record(64, 36),
        with_note=Record(61, 39),
        without_note=Record(54, 46),
        winners=Record(58, 41),
    )
    assert render.summary_text(s, [League.NBA, League.NFL]).split("\n") == [
        "📈 stats · season · nba + nfl",
        "winners: 58-41 (58.6%)",
        "unsure leans: 7-9 (43.8%) · 12 skipped",
        "unsure rate: 18% of games",
        "",
        "margins",
        "nba: avg off by 8.4 · within 3: 20% · within 5: 38% · within 10: 66%",
        "nfl: avg off by 7.1 · within a field goal: 29% · within 1 score: 52% · within 2 scores: 80%",
        "bias: nba +2.3 · nfl -0.4 (+ = u overrate ur pick)",
        "",
        "close games (pred <= 5 nba / 8 nfl): 51% · blowouts: 64%",
        "totals: avg off by 11.2 (32 games) · bias -3.1 (u guess low)",
        "with a reason: 61% · without: 54%",
    ]


def test_summary_text_single_league_bias_sentence():
    s = season(league=League.NBA, margins={League.NBA: MarginStats(5, 8.4, 2.3, {3: 0.2, 5: 0.4, 10: 0.6})},
               close=Record(1, 1), blowout=Record())
    text = render.summary_text(s, [League.NBA, League.NFL])
    assert text.startswith("📈 stats · season · nba\n")
    assert "bias: +2.3 (u overrate ur pick by ~2 pts)" in text
    assert "close games (pred <= 5): 50% · blowouts: —" in text


def test_summary_text_empty():
    s = season(winners=Record(), unsure_leans=Record(), unsure_skipped=0, unsure_rate=None, margins={})
    assert render.summary_text(s, [League.NBA]) == "📈 stats · season · nba\nno graded picks yet"


def test_history_selection_and_filters():
    win = played("BOS", "LAL", 112, 104, pick="BOS", margin=6)
    loss = played("BOS", "LAL", 100, 110, pick="BOS")
    lean_loss = played("BOS", "LAL", 100, 110, pick="BOS", confidence=U)
    skip = played("BOS", "LAL", 100, 110, confidence=U)
    none = played("BOS", "LAL", 100, 110)
    for i, g in enumerate([win, loss, lean_loss, skip, none]):
        g.start_time = MON - timedelta(days=i)
    games = [win, loss, lean_loss, skip, none]
    assert history(games) == [win, loss, lean_loss, skip]
    assert history(games, filter="misses") == [loss, lean_loss]
    assert history(games, filter="unsure") == [lean_loss, skip]
    assert history(games, n=2) == [win, loss]


def test_history_lines():
    lean = played("MIA", "BOS", 105, 100, pick="MIA", margin=2, confidence=U, note="coin flip, heat at home")
    assert render.history_lines(lean) == ['🤷✅ leaned MIA by 2 · won by 5', '   "coin flip, heat at home"']
    skip = played("GS", "LAL", 100, 110, confidence=U)
    assert render.history_lines(skip) == ["🤷 LAL @ GS · skipped"]


def test_history_text_fits_discord_limit():
    games = [played("BOS", "LAL", 112, 104, pick="BOS", margin=6, note="n" * 190) for _ in range(25)]
    text = render.history_text(games)
    assert len(text) <= 2000
    assert "trimmed to fit" in text
    assert render.history_text([]) == "🗒 no graded picks yet"
    assert render.history_text([], "misses") == "🗒 no misses yet"


def test_summary_text_shows_range_hit_when_there_are_range_picks():
    s = season(margins={League.NBA: MarginStats(8, 4.0, 1.0, {3: 0.5, 5: 0.6, 10: 0.9}, range_n=6, range_hit=0.5)})
    text = render.summary_text(s, [League.NBA, League.NFL])
    assert "nba: avg off by 4.0 · within 3: 50% · within 5: 60% · within 10: 90% · range hit 50% (6)" in text
    assert "range hit" not in render.summary_text(season(margins={League.NBA: MarginStats(8, 4.0, 1.0, {})}), [League.NBA])
