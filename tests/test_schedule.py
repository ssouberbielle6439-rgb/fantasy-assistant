import json
import os
from datetime import date, datetime, timedelta

import pytest
import requests

from fantasy_assistant import schedule, sleeper_stats
from fantasy_assistant.schedule import (LOCK_BEFORE_TIPOFF, Game, fantasy_week, games_to_come,
                                        nba_team, parse_games, still_to_come, team_games,
                                        tipoff_note)

ROWS = [
    {"gameId": "1", "gameDateEst": "2026-10-26T00:00:00Z",
     "homeTeam_teamTricode": "DEN", "awayTeam_teamTricode": "GSW"},
    {"gameId": "1", "gameDateEst": "2026-10-26T00:00:00Z",  # duplicate row
     "homeTeam_teamTricode": "DEN", "awayTeam_teamTricode": "GSW"},
    {"gameId": "2", "gameDateEst": "2026-10-28T00:00:00Z",
     "homeTeam_teamTricode": "NOP", "awayTeam_teamTricode": "DEN"},
    {"gameId": "3", "gameDateEst": "2026-11-02T00:00:00Z",
     "homeTeam_teamTricode": "DEN", "awayTeam_teamTricode": "PHX"},
]


def test_duplicates_removed():
    assert len(parse_games(ROWS)) == 3


def test_week_is_monday_to_sunday():
    week = fantasy_week(date(2026, 10, 27))  # a Tuesday
    assert week[0] == date(2026, 10, 26)
    assert week[-1] == date(2026, 11, 1)
    assert len(week) == 7


def test_team_games_in_week():
    games = parse_games(ROWS)
    week = fantasy_week(date(2026, 10, 27))
    den = team_games(games, "DEN", week)
    assert sorted(den) == [date(2026, 10, 26), date(2026, 10, 28)]  # Nov 2 is next week
    assert den[date(2026, 10, 26)].opponent_of("DEN") == "vs GSW"
    assert den[date(2026, 10, 28)].opponent_of("DEN") == "@NOP"


def test_team_aliases():
    assert nba_team("NO") == "NOP"
    assert nba_team("DEN") == "DEN"
    assert nba_team(None) is None


# ---------- Has today's game tipped off? ----------

SUNDAY = date(2026, 11, 1)
TOR_AT_LAL = Game("0022600157", SUNDAY, "LAL", "TOR")  # Quickley's game, 9pm Eastern


def test_sunday_11_01_quickley_9pm_game_still_to_come_at_7_22pm():
    # advise at 7:22pm treated Quickley's 9pm game as already played (the old
    # fixed 7pm cutoff), so the plan thought he had no games left.
    at_7_22pm = datetime(2026, 11, 1, 19, 22)
    today_statuses = {"TOR": "pre_game", "LAL": "pre_game"}
    to_come = games_to_come({SUNDAY: TOR_AT_LAL}, "TOR", at_7_22pm, today_statuses)
    assert to_come == {SUNDAY: TOR_AT_LAL}
    assert tipoff_note(to_come, SUNDAY) == LOCK_BEFORE_TIPOFF


def test_game_today_has_started_once_it_is_in_game_or_complete():
    at_9_05pm = datetime(2026, 11, 1, 21, 5)
    for status in ("in_game", "complete"):
        to_come = games_to_come({SUNDAY: TOR_AT_LAL}, "TOR", at_9_05pm, {"TOR": status})
        assert to_come == {}
        assert tipoff_note(to_come, SUNDAY) == ""


def test_early_tip_off_has_started_even_before_7pm():
    # A 3:30pm Sunday game is in_game at 4pm; the old cutoff still counted it.
    assert not still_to_come(SUNDAY, datetime(2026, 11, 1, 16, 0), "in_game")


def test_without_sleepers_schedule_today_falls_back_to_7pm():
    assert still_to_come(SUNDAY, datetime(2026, 11, 1, 18, 59), None)
    assert not still_to_come(SUNDAY, datetime(2026, 11, 1, 19, 0), None)
    # Sleeper unreachable (None), or the game not in its schedule (no entry for TOR).
    assert games_to_come({SUNDAY: TOR_AT_LAL}, "TOR", datetime(2026, 11, 1, 19, 22), None) == {}
    assert games_to_come({SUNDAY: TOR_AT_LAL}, "TOR", datetime(2026, 11, 1, 19, 22), {}) == {}


def test_other_days_ignore_the_status_and_the_clock():
    late_saturday = datetime(2026, 10, 31, 23, 30)
    assert still_to_come(SUNDAY, late_saturday, None)
    assert not still_to_come(date(2026, 10, 31), datetime(2026, 11, 1, 9, 0), None)


def test_postponed_game_today_is_not_still_to_come():
    assert not still_to_come(SUNDAY, datetime(2026, 11, 1, 12, 0), "postponed")


def test_tipoff_note_only_when_the_next_game_is_today():
    monday_game = Game("x", date(2026, 11, 2), "TOR", "BOS")
    assert tipoff_note({date(2026, 11, 2): monday_game}, SUNDAY) == ""


def test_wednesday_11_18_game_in_2nd_quarter_is_playing_now():
    from fantasy_assistant.schedule import playing_now
    wed, at_746 = date(2026, 11, 18), datetime(2026, 11, 18, 19, 46)
    assert playing_now(wed, at_746, "in_game")
    assert not still_to_come(wed, at_746, "in_game")  # started, so not "to come"
    assert not playing_now(wed, at_746, "pre_game")
    assert not playing_now(wed, at_746, "complete")
    assert not playing_now(wed, at_746, None)  # no status: can't tell
    assert not playing_now(date(2026, 11, 17), at_746, "in_game")  # not today


# ---------- Downloading: NBA.com, the saved copy, Sleeper (never crash) ----------

SEASON = "2026-27"


def timed_out(season):
    raise requests.exceptions.ReadTimeout("stats.nba.com read timed out (read timeout=60)")


def must_not_download(season):
    raise AssertionError("tried to download NBA.com's schedule")


def save_nba_com_copy(saved_on: datetime):
    """A saved NBA.com schedule (ROWS), last written at `saved_on`."""
    cache = schedule.DATA_DIR / f"schedule_{SEASON}.json"
    cache.write_text(json.dumps(ROWS), encoding="utf-8")
    os.utime(cache, (saved_on.timestamp(), saved_on.timestamp()))
    return cache


def save_sleeper_teams(teams: dict):
    sleeper_stats.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (sleeper_stats.DATA_DIR / f"sleeper_teams_{SEASON}.json").write_text(json.dumps(teams),
                                                                         encoding="utf-8")


def test_tuesday_12_15_nba_com_schedule_timeout_uses_cached_schedule(monkeypatch):
    # On 12/15, over a VPN, advise crashed with a ReadTimeout: the saved
    # schedule was from 11/26 (advise wasn't run in weeks 7-9), so it was past
    # the one-day limit and NBA.com's download timed out. The old copy is fine
    # to use: which teams play on which day barely changes mid-season.
    save_nba_com_copy(datetime(2026, 11, 26, 9, 58))
    monkeypatch.setattr(schedule, "_download_nba_com", timed_out)
    notes = []
    games = schedule.season_games(SEASON, note=notes.append)
    assert games == parse_games(ROWS)
    assert notes == ["NBA.com's schedule didn't download (ReadTimeout); "
                     "using the copy saved 11/26"]


def test_nba_com_timeout_with_no_saved_copy_uses_sleepers_schedule(monkeypatch):
    save_sleeper_teams({"g1": ["2026-12-16", "NO", "GS"], "g2": ["2026-12-15", "DEN", "PHO"]})
    monkeypatch.setattr(schedule, "_download_nba_com", timed_out)
    notes = []
    games = schedule.season_games(SEASON, note=notes.append)
    # Sorted by day, in NBA.com's team spelling, so team_games finds them.
    assert games == [Game("g2", date(2026, 12, 15), "DEN", "PHX"),
                     Game("g1", date(2026, 12, 16), "NOP", "GSW")]
    assert notes == ["NBA.com's schedule didn't download (ReadTimeout); "
                     "using Sleeper's schedule"]
    assert not (schedule.DATA_DIR / f"schedule_{SEASON}.json").exists()  # nothing saved as NBA.com's


def test_sleepers_schedule_is_downloaded_if_its_not_saved(monkeypatch):
    data = [{"game_id": "g1", "date": "2026-12-16", "status": "pre_game",
             "home": {"team": "SA"}, "away": {"team": "NY"}}]
    monkeypatch.setattr(sleeper_stats, "_get_json", lambda path: data)
    monkeypatch.setattr(schedule, "_download_nba_com", timed_out)
    games = schedule.season_games(SEASON, note=lambda text: None)
    assert games == [Game("g1", date(2026, 12, 16), "SAS", "NYK")]


def test_both_schedules_down_and_nothing_saved_says_so(monkeypatch):
    def sleeper_down(path):
        raise sleeper_stats.SleeperStatsUnavailable("couldn't reach Sleeper")
    monkeypatch.setattr(sleeper_stats, "_get_json", sleeper_down)
    monkeypatch.setattr(schedule, "_download_nba_com", timed_out)
    with pytest.raises(schedule.ScheduleUnavailable, match="couldn't reach Sleeper"):
        schedule.season_games(SEASON, note=lambda text: None)


def test_schedule_saved_today_is_used_without_downloading(monkeypatch):
    save_nba_com_copy(datetime.now())
    monkeypatch.setattr(schedule, "_download_nba_com", must_not_download)
    notes = []
    assert schedule.season_games(SEASON, note=notes.append) == parse_games(ROWS)
    assert notes == []


def test_schedule_is_kept_for_a_week(monkeypatch):
    # It rarely changes mid-season, so a copy under a week old isn't
    # downloaded again (a day until 12/15, which meant a 60-second wait on
    # every run while NBA.com timed out).
    save_nba_com_copy(datetime.now() - timedelta(days=6, hours=23))
    monkeypatch.setattr(schedule, "_download_nba_com", must_not_download)
    assert schedule.season_games(SEASON, note=lambda text: None) == parse_games(ROWS)


def test_old_schedule_is_replaced_when_nba_com_answers(monkeypatch):
    cache = save_nba_com_copy(datetime(2026, 11, 26, 9, 58))
    fresh = ROWS[:1]
    monkeypatch.setattr(schedule, "_download_nba_com", lambda season: fresh)
    notes = []
    assert schedule.season_games(SEASON, note=notes.append) == parse_games(fresh)
    assert json.loads(cache.read_text(encoding="utf-8")) == fresh
    assert notes == []
