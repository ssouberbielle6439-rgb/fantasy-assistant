"""The strategy numbers in .env (settings.py): the defaults, reading them, and
that they reach the advice. The advice tests use the frozen week 2 from
test_service.py."""

from datetime import date, datetime

import pytest

from fantasy_assistant import service
from fantasy_assistant.settings import PLAY_CHANCE, Settings, from_env
from fantasy_assistant.status import play_chances
from test_service import MURRAY, PLAYERS, FrozenWeek, lineup_with_saved_locks

SATURDAY, SUNDAY = date(2026, 10, 31), date(2026, 11, 1)


@pytest.fixture
def week(monkeypatch, tmp_path):
    return FrozenWeek(monkeypatch, tmp_path)


# ---------- Reading them ----------

def test_no_settings_gives_santiagos_values_and_no_warnings():
    settings, warnings = from_env({})
    assert settings == Settings() and warnings == []
    assert settings.lock_target == 25
    assert (settings.floor_on(SATURDAY), settings.floor_on(SUNDAY)) == (23, 20)
    assert settings.play_chance["GTD"] == (0.65, 0.85)


def test_blank_settings_count_as_missing():
    assert from_env({"LOCK_FLOOR_POINTS": " ", "PLAY_CHANCE_GTD": ""}) == (Settings(), [])


def test_settings_from_env_replace_the_defaults():
    settings, warnings = from_env({"LOCK_TARGET_POINTS": "40", "LOCK_FLOOR_POINTS": "35.5",
                                   "LAST_DAY_FLOOR_POINTS": "30", "PLAY_CHANCE_GTD": "50/75",
                                   "PLAY_CHANCE_REGULAR": " 99% / 98% "})
    assert warnings == []
    assert settings.lock_target == 40
    assert (settings.floor_on(SATURDAY), settings.floor_on(SUNDAY)) == (35.5, 30)
    assert settings.play_chance["GTD"] == (0.50, 0.75)
    assert settings.play_chance[None] == (0.99, 0.98)
    assert settings.play_chance["Out"] == PLAY_CHANCE["Out"]   # the rest keep their defaults


@pytest.mark.parametrize("name, bad", [
    ("LOCK_TARGET_POINTS", "twenty"), ("LOCK_FLOOR_POINTS", "-5"), ("LOCK_FLOOR_POINTS", "nan"),
    ("PLAY_CHANCE_GTD", "65"), ("PLAY_CHANCE_GTD", "65/850"), ("PLAY_CHANCE_GTD", "a/b"),
])
def test_an_unreadable_setting_warns_and_uses_the_default(name, bad):
    settings, [warning] = from_env({name: bad})
    assert settings == Settings()
    assert name in warning and repr(bad) in warning


def test_a_misspelled_status_warns_instead_of_being_ignored_silently():
    settings, [warning] = from_env({"PLAY_CHANCE_OUTT": "0/0"})
    assert settings == Settings()
    assert "PLAY_CHANCE_OUTT" in warning and "PLAY_CHANCE_OUT," in warning


def test_a_floor_above_the_target_warns_but_is_kept():
    settings, [warning] = from_env({"LOCK_FLOOR_POINTS": "30"})
    assert settings.lock_floor == 30 and "out of order" in warning


# ---------- The chance to play ----------

def test_ir_status_is_out_for_the_week_not_a_game_time_decision():
    # Santiago, 12/30: a player listed as IR is out for an extended period.
    # Sleeper's "IR" wasn't in the table, so it used to count as GTD (65/85).
    assert play_chances("IR", 3) == [0, 0, 0]


def test_play_chances_use_the_users_table():
    mine = from_env({"PLAY_CHANCE_DTD": "10/20"})[0].play_chance
    assert play_chances("day to day", 2, mine) == [0.10, 0.20]


# ---------- They reach the advice ----------

def test_the_users_floor_and_target_reach_advise(week, monkeypatch):
    monkeypatch.setenv("LOCK_TARGET_POINTS", "33")
    monkeypatch.setenv("LOCK_FLOOR_POINTS", "31.5")
    team = service.load_team()
    advice = service.advise(team, lineup_with_saved_locks(team, week.now), week.now)
    assert (advice.target, advice.floor) == (33, 31.5)
    assert service.floor_label(advice.floor) == "held back by today's 31.5-point floor"


def test_the_users_last_day_floor_is_used_on_sunday(week, monkeypatch):
    monkeypatch.setenv("LAST_DAY_FLOOR_POINTS", "12")
    week.at(datetime(2026, 11, 1, 12, 0))
    team = service.load_team()
    assert service.advise(team, lineup_with_saved_locks(team, week.now), week.now).floor == 12


def test_the_users_chances_reach_advise_week_and_injuries(week, monkeypatch):
    monkeypatch.setitem(PLAYERS[MURRAY], "injury_status", "GTD")
    monkeypatch.setenv("PLAY_CHANCE_GTD", "10/20")
    team = service.load_team()
    advice = service.advise(team, lineup_with_saved_locks(team, week.now), week.now)
    assert advice.games_left[MURRAY][0].forecast.play_prob == 0.10
    row = next(r for r in service.week_grid(team, week.now).rows if r.player_id == MURRAY)
    assert row.next_chance == 0.10
    row = next(r for r in service.injury_report(team, week.now).rows if r.player_id == MURRAY)
    assert row.chance == 0.10


def test_lock_decision_reports_the_users_target_for_a_player_not_starting(week, monkeypatch):
    # It gave the default 25 here, whatever .env said.
    monkeypatch.setenv("LOCK_TARGET_POINTS", "33")
    team = service.load_team()
    team.players = {**team.players, "bench": {"first_name": "Bench", "last_name": "Guy"}}
    call = service.lock_decision(team, "bench", 30.0, week.now)
    assert call.verdict == "NOT_STARTING" and call.target == 33


def test_a_bad_setting_is_one_of_the_teams_warnings(week, monkeypatch):
    monkeypatch.setenv("LOCK_FLOOR_POINTS", "high")
    assert any("LOCK_FLOOR_POINTS='high'" in w for w in service.load_team().warnings)
