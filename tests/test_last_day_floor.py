"""The lower floor applies on the week's last day with NBA games, not always
Sunday (Santiago, 12/30). In All-Star week 2027 that's Thursday 2/18.

The advice tests move the frozen week from test_service.py to that Thursday,
with the real NBA schedule for our players' teams (Tuesday to Thursday).
"""

from datetime import date, datetime

import pytest

from fantasy_assistant import service, sleeper, winprob
from fantasy_assistant.schedule import Game, fantasy_week, last_game_day
from fantasy_assistant.settings import Settings
from test_service import MOBLEY, FrozenWeek
from test_win_probability import add_opponent

WEDNESDAY, THURSDAY, FRIDAY = date(2027, 2, 17), date(2027, 2, 18), date(2027, 2, 19)
THURSDAY_NOON = datetime(2027, 2, 18, 12, 0)
ALL_STAR_WEEK = [("2027-02-16", "LAC", "HOU"), ("2027-02-16", "CLE", "MIL"),
                 ("2027-02-16", "POR", "NOP"), ("2027-02-17", "CLE", "MIL"),
                 ("2027-02-17", "DEN", "UTA"), ("2027-02-18", "LAL", "HOU"),
                 ("2027-02-18", "POR", "IND")]   # (day, home, away)


def row(day, home, away):
    return {"game_id": f"{day}-{home}", "date": day, "week": 18, "status": "pre_game",
            "home": {"team": home}, "away": {"team": away}}


@pytest.fixture
def all_star(monkeypatch, tmp_path):
    week = FrozenWeek(monkeypatch, tmp_path)
    week.rows = week.rows + [row(*g) for g in ALL_STAR_WEEK]
    monkeypatch.setattr(sleeper, "get_state", lambda sport="nba": {"week": 18})
    return week.at(THURSDAY_NOON)


def mobley_at_21_5(team):
    """The lineup, with 21.5 in hand for Mobley in F. He has no games left
    and Smith Jr. (tonight at LAL) could still fill F, so the floor matters."""
    lineup = service.current_lineup(team, THURSDAY_NOON)
    next(s for s in lineup.slots if s.player_id == MOBLEY).score = 21.5
    return lineup


# ---------- Which day is the last ----------

def test_last_game_day_is_thursday_in_all_star_week_and_sunday_otherwise():
    games = [Game(f"{d}{h}", date.fromisoformat(d), h, a) for d, h, a in ALL_STAR_WEEK]
    assert last_game_day(games, fantasy_week(WEDNESDAY)) == THURSDAY
    sunday = Game("s", date(2027, 2, 28), "BOS", "NYK")
    assert last_game_day(games + [sunday], fantasy_week(date(2027, 2, 25))) == sunday.day
    assert last_game_day(games, fantasy_week(date(2027, 3, 1))) is None   # no games that week


def test_the_floor_drops_from_the_last_game_day_on():
    s = Settings()
    assert [s.floor_on(d, THURSDAY) for d in (WEDNESDAY, THURSDAY, FRIDAY)] == [23, 20, 20]
    assert s.floor_on(date(2027, 2, 21)) == 20   # no schedule: Sunday, as before


# ---------- The advice ----------

def test_all_star_thursday_2_18_locks_mobleys_21_5_under_the_20_floor(all_star):
    team = service.load_team()
    advice = service.advise(team, mobley_at_21_5(team), THURSDAY_NOON)
    assert (advice.floor, advice.last_day) == (20, THURSDAY)
    assert MOBLEY in [step.move.player_id for step in advice.locks] and not advice.held


def test_the_same_thursday_with_a_game_on_sunday_holds_it_back(all_star):
    all_star.rows.append(row("2027-02-21", "BOS", "NYK"))
    team = service.load_team()
    advice = service.advise(team, mobley_at_21_5(team), THURSDAY_NOON)
    assert advice.floor == 23
    assert [h.player_id for h in advice.held] == [MOBLEY]


def test_lock_decision_uses_the_last_days_floor_even_for_a_bench_player(all_star):
    team = service.load_team()
    assert service.lock_decision(team, MOBLEY, 21.5, THURSDAY_NOON).verdict == "LOCK"
    bench = service.lock_decision(team, "not starting", 21.5, THURSDAY_NOON)
    assert (bench.verdict, bench.floor) == ("NOT_STARTING", 20)


def test_the_simulated_weeks_drop_the_floor_on_thursday_too(all_star, monkeypatch):
    add_opponent(all_star, monkeypatch)
    floors, simulate = [], winprob.simulate

    def spy(weeks, theirs, games, floor, *rest):
        floors.append([floor(d) for d in (WEDNESDAY, THURSDAY)])
        return simulate(weeks, theirs, games, floor, *rest)
    monkeypatch.setattr(winprob, "simulate", spy)
    team = service.load_team()
    lineup = mobley_at_21_5(team)
    advice = service.advise(team, lineup, THURSDAY_NOON)
    opponent, problem = service.load_opponent(team, 18, THURSDAY_NOON)
    assert problem is None
    service.win_probability(team, lineup, advice, opponent, THURSDAY_NOON, sims=200)
    assert floors and all(f == [23, 20] for f in floors)
