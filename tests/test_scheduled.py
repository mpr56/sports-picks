import copy
from dataclasses import replace
from datetime import date, timedelta

from core.config import Config
from core.models import League, Result, SentMessage, Status
from core.slate import chunk
from core.store import MemoryStore
from handlers.scheduled import run_once
from tests.conftest import NOW, load

CFG = Config()
FILES = {
    (League.NBA, date(2026, 11, 29)): "nba_day.json",
    (League.NBA, date(2026, 11, 30)): "nba_scheduled.json",
    (League.NFL, date(2026, 11, 29)): "nfl_sunday.json",
    (League.NFL, date(2026, 11, 30)): "nfl_monday.json",
}


class FakeMessenger:
    def __init__(self):
        self.calls = []
        self._n = 0

    def send_slate(self, games):
        self.calls.append(("slate", games))
        out = []
        for part in chunk(games, 5):
            self._n += 1
            out.append(SentMessage(f"m{self._n}", part))
        return out

    def send_reminder(self, games):
        self.calls.append(("reminder", games))

    def send_results(self, graded, stats):
        self.calls.append(("results", graded, stats))

    def update_slate_message(self, message_id, games, timeout=None):
        self.calls.append(("update", message_id, games))

    def send_alert(self, text):
        self.calls.append(("alert", text))

    def kinds(self):
        return [c[0] for c in self.calls]


def getter_from(files):
    def get(league, day):
        return copy.deepcopy(files[(league, day)]) if (league, day) in files else {"events": []}

    return get


def loaded():
    return {k: load(v) for k, v in FILES.items()}


def finish_all(payload, home_wins=True):
    for e in payload["events"]:
        e["status"]["type"].update(state="post", name="STATUS_FINAL", completed=True)
        for c in e["competitions"][0]["competitors"]:
            is_winner = (c["homeAway"] == "home") == home_wins
            c["score"] = "110" if is_winner else "100"
            c["winner"] = is_winner
    return payload


def test_full_day_cycle():
    store, msgr = MemoryStore(), FakeMessenger()
    files = loaded()

    # Evening, Mon 30 Nov 18:00 Sydney. Yesterday's finals have no picks: no recap.
    s = run_once("evening", NOW, CFG, store, msgr, getter_from(files))
    assert s.errors == []
    assert "results" not in msgr.kinds()
    [(_, slate)] = [c for c in msgr.calls if c[0] == "slate"]
    assert len(slate) == 8  # 7 NBA + MNF
    assert all(g.discord_message_id for g in store.games_between(NOW, NOW + timedelta(hours=24)))

    # Pick three games.
    nba = [g for g in slate if g.league == League.NBA]
    nfl = [g for g in slate if g.league == League.NFL]
    store.save_pick(League.NBA, nba[0].event_id, nba[0].home, NOW)
    store.save_pick(League.NBA, nba[1].event_id, nba[1].away, NOW)
    store.save_pick(League.NFL, nfl[0].event_id, nfl[0].home, NOW)

    # Re-running the evening does not resend the slate.
    msgr.calls.clear()
    run_once("evening", NOW + timedelta(minutes=5), CFG, store, msgr, getter_from(files))
    assert msgr.kinds() == []

    # Morning, Tue 04:00 Sydney: reminder for the 5 unpicked games.
    morning = NOW + timedelta(hours=10)
    run_once("morning", morning, CFG, store, msgr, getter_from(files))
    [(_, unpicked)] = [c for c in msgr.calls if c[0] == "reminder"]
    assert len(unpicked) == 5 and all(g.pick is None for g in unpicked)

    # Next evening: everything finished, home teams won.
    msgr.calls.clear()
    finish_all(files[(League.NBA, date(2026, 11, 30))])
    finish_all(files[(League.NFL, date(2026, 11, 30))])
    run_once("evening", NOW + timedelta(hours=24), CFG, store, msgr, getter_from(files))
    [(_, graded, stats)] = [c for c in msgr.calls if c[0] == "results"]
    results = {g.event_id: g.result for g in graded}
    assert results[nba[0].event_id] == Result.WIN
    assert results[nba[1].event_id] == Result.LOSS
    assert results[nfl[0].event_id] == Result.WIN
    assert sum(r == Result.NO_PICK for r in results.values()) == 5
    assert (stats.winners.wins, stats.winners.losses) == (2, 1)
    assert stats.streak in ("W1", "W2", "L1")

    # The recap is only sent once.
    msgr.calls.clear()
    run_once("evening", NOW + timedelta(hours=24, minutes=5), CFG, store, msgr, getter_from(files))
    assert "results" not in msgr.kinds()


def test_morning_grades_but_recap_waits_for_evening():
    store, msgr = MemoryStore(), FakeMessenger()
    files = loaded()
    run_once("evening", NOW, CFG, store, msgr, getter_from(files))
    g = next(x for x in store.games_between(NOW, NOW + timedelta(hours=24)) if x.league == League.NFL)
    store.save_pick(League.NFL, g.event_id, g.home, NOW)

    # MNF kicks off Tue 12:15pm Sydney; it finishes after Tuesday's evening
    # run (say it ran long) and is graded by Wednesday's 04:00 run.
    finish_all(files[(League.NFL, date(2026, 11, 30))])
    msgr.calls.clear()
    run_once("morning", NOW + timedelta(hours=34), CFG, store, msgr, getter_from(files))
    assert "results" not in msgr.kinds()
    assert store.get_game(League.NFL, g.event_id).result == Result.WIN

    run_once("evening", NOW + timedelta(hours=48), CFG, store, msgr, getter_from(files))
    [(_, graded, _)] = [c for c in msgr.calls if c[0] == "results"]
    assert g.event_id in {x.event_id for x in graded}


def test_in_progress_game_stays_pending_until_final():
    store, msgr = MemoryStore(), FakeMessenger()
    files = loaded()
    run_once("evening", NOW, CFG, store, msgr, getter_from(files))
    live = store.get_game(League.NBA, "401910059")
    assert live.status == Status.LIVE and live.result == Result.PENDING


def test_fetch_failure_alerts_and_continues():
    store, msgr = MemoryStore(), FakeMessenger()
    files = loaded()
    files[(League.NFL, date(2026, 11, 30))] = {"unexpected": "shape"}
    s = run_once("evening", NOW, CFG, store, msgr, getter_from(files))
    assert s.errors and msgr.calls[0][0] == "alert"
    assert "⚠️ fixtures fetch failed" in msgr.calls[0][1]
    [(_, slate)] = [c for c in msgr.calls if c[0] == "slate"]
    assert {g.league for g in slate} == {League.NBA}


def test_dry_run_does_not_mark_messages_sent():
    store, msgr = MemoryStore(), FakeMessenger()
    run_once("evening", NOW, replace(CFG, dry_run=True), store, msgr, getter_from(loaded()))
    assert "slate" in msgr.kinds()
    assert all(g.discord_message_id is None for g in store.games_between(NOW, NOW + timedelta(hours=24)))


def test_no_games_no_messages():
    store, msgr = MemoryStore(), FakeMessenger()
    run_once("evening", NOW, CFG, store, msgr, getter_from({}))
    run_once("morning", NOW, CFG, store, msgr, getter_from({}))
    assert msgr.calls == []
