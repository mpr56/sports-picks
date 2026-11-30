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
