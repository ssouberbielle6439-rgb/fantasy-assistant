"""odds_review.py: grading the odds calls that disagreed with the points call,
the summary, and the calibration check. Pure functions on made-up advice log
runs (no network). Player ids, the league and the opponent are made up, since
the repo is public; the week 6 numbers are Santiago's real ones.
"""

from datetime import date

import pytest

from fantasy_assistant import odds_review
from fantasy_assistant.advice_log import PENDING, RIGHT, WRONG, SlotOutcome
from fantasy_assistant.odds_review import (LOST, NO_CHANGE, ODDS, POINTS, TIED, UNKNOWN,
                                           WON, WOULD_LOSE, WOULD_TIE, WOULD_WIN,
                                           Forecast, OddsDisagreement, WeekFinal)

WEEK6 = "2026-11-23"          # Mon 11/23 - Sun 11/29
HUNTER, BROOKS = "7001", "7002"
SUNDAY = "2026-11-29"
AFTER_WEEK6 = date(2026, 12, 15)


def odds_call(player_id=HUNTER, score=20.7, points="HELD", points_slot="PF", odds="LOCK",
              odds_slot="PF", points_percent=23, odds_percent=33, given_up=-7.1, shown=True):
    return {"player_id": player_id, "score": score, "from": points_slot or "UTIL",
            "points": points, "points_slot": points_slot, "odds": odds, "odds_slot": odds_slot,
            "points_percent": points_percent, "odds_percent": odds_percent,
            "points_given_up": given_up, "shown": shown}


def run(run_id, calls=(), time="2026-11-26T09:57:00", week_start=WEEK6, percent=23,
        games_left=None):
    """One saved advise run with a win probability and its odds calls."""
    return {"id": run_id, "time": time, "week": 6, "week_start": week_start,
            "first_day": time[:10], "slots": [], "locks": [], "held": [],
            "games_left": games_left if games_left is not None else {HUNTER: [SUNDAY]},
            "names": {HUNTER: "D. Hunter", BROOKS: "D. Brooks"},
            "win_probability": {"percent": percent, "opponent": "Rival Five",
                                "odds_calls": list(calls)}}


def final(result=None, mine=239.7, theirs=212.3, mine_sleeper=249.8, theirs_sleeper=198.4,
          theirs_ours="same", app=None):
    """Week 6's totals: ours, then Sleeper's API's (fetched 12/15)."""
    f = WeekFinal(WEEK6, 6, "Rival Five", mine, mine_sleeper,
                  theirs if theirs_ours == "same" else theirs_ours, theirs_sleeper, result)
    if app:
        f.app_mine, f.app_theirs = app
    return f


def grade(entries, points=None, locked=None, today=AFTER_WEEK6):
    """odds_disagreements with Hunter's games (`points`: date -> score) and the
    week's saved locks (`locked`: slot -> (player, score))."""
    outcomes = {slot: SlotOutcome(pid, score, True, True)
                for slot, (pid, score) in (locked or {}).items()}
    return odds_review.odds_disagreements(
        entries, {WEEK6: outcomes}, {HUNTER: points or {}, BROOKS: {}}, today)


# ---------- The week's final totals ----------

def test_their_total_is_ours_with_saved_locks_else_sleepers():
    assert (final().theirs, final().theirs_is_sleepers) == (212.3, False)
    no_locks = final(theirs_ours=None)
    assert (no_locks.theirs, no_locks.theirs_is_sleepers) == (198.4, True)


def test_the_margin_is_the_sleeper_apps_score_when_typed_else_ours():
    assert final().margin == 27.4
    assert final(app=(274.2, 241.1)).margin == 33.1
    assert final(app=(274.2, 241.1)).score_text == "274.2 to 241.1 (Sleeper app)"
    assert final().score_text == "239.7 to 212.3"


def test_the_default_winner_is_offered_only_when_ours_and_sleepers_agree():
    assert final().suggested == WON
    assert final(mine=200.0, mine_sleeper=190.0).suggested == LOST
    assert final(mine_sleeper=190.0).suggested is None         # ours won, Sleeper's lost
    assert final(app=(200.0, 250.0)).suggested == WON          # the app's score doesn't change it


def test_outcome_rounds_to_one_decimal_and_a_tie_is_worth_half():
    assert [odds_review.outcome(m) for m in (0.04, -0.06, 3.0)] == [TIED, LOST, WON]
    assert [odds_review.win_value(r) for r in (WON, TIED, LOST)] == [1.0, 0.5, 0.0]


# ---------- Finding and grading the disagreements ----------

def test_only_the_odds_calls_advise_showed_are_disagreements():
    entry = run(1, [odds_call(), odds_call(BROOKS, 19.1, "PASS", None, "PASS", None,
                                           shown=False)])
    [d] = odds_review.disagreements_in(entry)
    assert (d.player, d.score, d.points, d.odds, d.odds_slot) == ("D. Hunter", 20.7, "HELD",
                                                                  "LOCK", "PF")
    assert odds_review.disagreements_in({**entry, "win_probability": None}) == []


def test_a_disagreement_repeated_in_later_runs_is_graded_once():
    [d] = grade([run(21, [odds_call()]), run(22, [odds_call()], time="2026-11-26T10:04:00")],
                {date(2026, 11, 29): 2.1})
    assert (d.run_id, d.also_in) == (21, [22])


def test_odds_lock_is_right_when_his_next_game_was_lower():
    [d] = grade([run(1, [odds_call()])], {date(2026, 11, 29): 2.1})
    assert (d.verdict, d.detail) == (RIGHT, "next game 2.1, lower")


def test_odds_pass_is_right_when_his_next_game_beat_the_score():
    call = odds_call(points="LOCK", points_slot="PF", odds="PASS", odds_slot=None, given_up=1.5)
    [d] = grade([run(1, [call])], {date(2026, 11, 29): 25.0})
    assert d.verdict == RIGHT
    [d] = grade([run(1, [call])], {date(2026, 11, 29): 12.0})
    assert d.verdict == WRONG


def test_odds_call_is_pending_until_his_next_game_is_played():
    [d] = grade([run(1, [odds_call()])], today=date(2026, 11, 27))
    assert d.verdict == PENDING and d.given_up is None


def test_a_dnp_next_game_counts_as_0_for_the_pass():
    [d] = grade([run(1, [odds_call()])], {})   # Sunday came and went without a box score
    assert d.later[0].dnp and d.result_of(POINTS) == 0.0 and d.result_of(ODDS) == 20.7


def test_with_no_games_left_he_keeps_the_score_either_way():
    [d] = grade([run(1, [odds_call()], games_left={})])
    assert d.result_of(POINTS) == d.result_of(ODDS) == 20.7 and d.given_up == 0.0


# ---------- Which call you followed (from the saved locks) ----------

@pytest.mark.parametrize("call, locked, followed", [
    # Points HELD, odds LOCK in PF
    (odds_call(), {}, POINTS),                                  # not locked: passed
    (odds_call(), {"PF": (HUNTER, 20.7)}, ODDS),                # locked this score
    (odds_call(), {"PF": (HUNTER, 25.4)}, POINTS),              # a later game locked: passed this one
    # Points LOCK in PF, odds PASS
    (odds_call(points="LOCK", odds="PASS", odds_slot=None), {}, ODDS),
    (odds_call(points="LOCK", odds="PASS", odds_slot=None), {"UTIL": (HUNTER, 20.7)}, POINTS),
    # Both lock, in different slots: the slot he's locked in decides
    (odds_call(points="LOCK", points_slot="PF", odds_slot="UTIL"), {"UTIL": (HUNTER, 20.7)}, ODDS),
    (odds_call(points="LOCK", points_slot="PF", odds_slot="UTIL"), {"PF": (HUNTER, 20.7)}, POINTS),
    (odds_call(points="LOCK", points_slot="PF", odds_slot="UTIL"), {"C": (HUNTER, 20.7)}, None),
    (odds_call(points="LOCK", points_slot="PF", odds_slot="UTIL"), {}, None),   # locked neither
])
def test_which_call_you_followed_comes_from_the_saved_locks(call, locked, followed):
    [d] = grade([run(1, [call])], {date(2026, 11, 29): 2.1}, locked)
    assert d.followed == followed


# ---------- The matchup grade ----------

def graded_hunter(next_game=2.1, followed=POINTS):
    d = OddsDisagreement(1, WEEK6, HUNTER, "D. Hunter", 20.7, "HELD", "PF", "LOCK", "PF",
                         23, 33, -7.1)
    d.later = odds_review.later_games(run(1), HUNTER, {date(2026, 11, 29): next_game},
                                      AFTER_WEEK6)
    d.followed = followed
    return d


@pytest.mark.parametrize("margin_app, followed, label, new_margin", [
    ((274.2, 241.1), POINTS, NO_CHANGE, "+51.7"),   # won by 33.1, Hunter's lock adds 18.6
    ((250.0, 260.0), POINTS, WOULD_WIN, "+8.6"),    # lost by 10.0
    ((250.0, 268.6), POINTS, WOULD_TIE, "+0.0"),    # lost by 18.6
    ((260.0, 250.0), ODDS, WOULD_LOSE, "-8.6"),     # won by 10 with the lock; passing gave 2.1
])
def test_matchup_grade_swaps_the_other_calls_result_into_the_margin(margin_app, followed,
                                                                    label, new_margin):
    result = odds_review.outcome(margin_app[0] - margin_app[1])
    d = graded_hunter(followed=followed)
    odds_review.grade_matchup(d, final(result, app=margin_app), week_over=True)
    assert d.matchup == label
    assert d.matchup_detail.endswith(f"-> {new_margin}")


def test_matchup_is_pending_until_the_week_is_over_and_confirmed():
    d = graded_hunter()
    odds_review.grade_matchup(d, final(), week_over=False)
    assert (d.matchup, d.matchup_detail) == (PENDING, "week not over")
    odds_review.grade_matchup(d, final(result=None), week_over=True)
    assert (d.matchup, d.matchup_detail) == (PENDING, "confirm who won this week")


def test_matchup_cant_tell_without_totals_or_when_ours_contradict_the_answer():
    d = graded_hunter()
    odds_review.grade_matchup(d, None, week_over=True)
    assert (d.matchup, d.matchup_detail) == (UNKNOWN, "no final totals for this week")
    odds_review.grade_matchup(d, final(LOST), week_over=True)   # ours say +27.4
    assert d.matchup == UNKNOWN and "don't match the result you confirmed (lost)" in (
        d.matchup_detail)
    assert d.points_week is None and d.odds_week is None


def test_the_apps_score_settles_it_when_ours_contradict_the_answer():
    d = graded_hunter()
    odds_review.grade_matchup(d, final(LOST, app=(230.0, 260.0)), week_over=True)
    assert d.matchup == NO_CHANGE   # lost by 30.0; +18.6 isn't enough


def test_matchup_cant_tell_when_you_followed_neither_call():
    d = graded_hunter(followed=None)
    odds_review.grade_matchup(d, final(WON), week_over=True)
    assert (d.matchup, d.matchup_detail) == (UNKNOWN, "you followed neither call")


# ---------- The summary ----------

def test_summary_signs_matchup_effect_and_points_given_up():
    gains = graded_hunter()                           # odds lock: 20.7 instead of 2.1
    odds_review.grade_matchup(gains, final(LOST, app=(250.0, 260.0)), week_over=True)
    costs = graded_hunter(next_game=30.0)             # odds lock: 20.7 instead of 30.0
    odds_review.grade_matchup(costs, final(WON, app=(255.0, 250.0)), week_over=True)
    gains.verdict, costs.verdict = RIGHT, WRONG
    s = odds_review.summarize([gains, costs])
    assert (s.disagreed, s.right, s.graded) == (2, 1, 2)
    assert (gains.matchup, costs.matchup) == (WOULD_WIN, WOULD_LOSE)
    assert (s.won, s.lost, s.effect, s.matchups_graded) == (1, 1, 0.0, 2)
    # given up = points result minus odds result: (2.1 - 20.7) + (30.0 - 20.7)
    assert (s.given_up, s.expected_given_up) == (-9.3, -14.2)


def test_summary_before_any_next_game_has_no_points_given_up():
    d = graded_hunter()
    d.later = odds_review.later_games(run(1), HUNTER, {}, date(2026, 11, 27))
    s = odds_review.summarize([d])
    assert (s.given_up, s.expected_given_up, s.graded) == (None, None, 0)


# ---------- Calibration ----------

def test_one_forecast_per_day_the_days_last_run_confirmed_weeks_only():
    entries = [run(1, time="2026-11-24T18:42:00", percent=11),
               run(2, time="2026-11-24T18:44:00", percent=12),      # same day, later: counts
               run(3, time="2026-11-26T09:57:00", percent=23),
               run(4, time="2026-12-01T10:00:00", week_start="2026-11-30", percent=60),
               {**run(5, time="2026-11-27T10:00:00"), "win_probability": {"percent": None}}]
    forecasts = odds_review.daily_forecasts(entries, {WEEK6: WON})   # week 7 unconfirmed
    assert [(f.day.day, f.percent) for f in forecasts] == [(24, 12), (26, 23)]


def test_calibration_groups_in_ranges_of_10_with_100_in_the_top_range():
    def f(week, percent, result):
        return Forecast(week, date(2026, 11, 24), percent, result)
    rows = odds_review.calibration([f("w1", 91, WON), f("w2", 100, WON), f("w2", 95, TIED),
                                    f("w3", 23, LOST), f("w3", 29, WON)])
    assert [(r.low, r.high, r.forecasts, r.wins, r.weeks) for r in rows] == [
        (20, 29, 2, 1.0, 1), (90, 100, 3, 2.5, 2)]
    assert rows[0].average == 26.0 and rows[1].won_percent == pytest.approx(83.33, abs=0.01)


# ---------- Week 6 (Santiago's real numbers) ----------

def test_week6_hunter_odds_lock_at_20_7_right_matchup_no_change():
    """Thu 11/26: Hunter's 20.7 was HELD by the 23 floor; the odds said LOCK in
    PF (23% -> 33%). He wasn't locked, and his next game (Sunday) was 2.1. You
    won 274.2 to 241.1 (the Sleeper app); locking him would have added 18.6."""
    entries = [run(21, [odds_call()]), run(22, [odds_call()], time="2026-11-26T10:04:00")]
    [d] = grade(entries, {date(2026, 11, 29): 2.1}, {"PF": ("7003", 17.1)})
    odds_review.grade_matchup(d, final(WON, app=(274.2, 241.1)), week_over=True)
    assert (d.verdict, d.followed, d.given_up, d.also_in) == (RIGHT, POINTS, -18.6, [22])
    assert d.matchup == NO_CHANGE
    assert d.matchup_detail == "the odds call: 20.7 instead of 2.1, margin +33.1 -> +51.7"
    s = odds_review.summarize([d])
    assert (s.effect, s.given_up, s.expected_given_up, s.right, s.graded) == (
        0.0, -18.6, -7.1, 1, 1)
