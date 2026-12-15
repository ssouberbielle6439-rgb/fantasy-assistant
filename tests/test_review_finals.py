"""Win probability in `review` (commit 3): each finished week's final totals,
who won (Santiago's answer, saved in results.json), and the odds calls'
matchup grades. On the frozen week 2 from test_service.py against Rival Five
from test_win_probability.py (made-up league and rosters; real box scores).

Friday noon's advice: LOCK Clingan in C (22.8), PASS Murray (23.4) and PASS
Smith Jr. (14.4); Mobley was locked in F at 27.9. A made-up odds call is added
to that run: odds say LOCK Smith Jr. 14.4 in UTIL. His next game was 16.2.
At the end of the week (Monday morning):
  ours   105.4 = Murray 34.4 + Mobley 27.9 (saved lock) + Clingan 11.4 + Smith Jr. 31.7
  Sleeper's API: 71.4 for each team (both use the frozen week's slot numbers)
"""

from datetime import date, datetime

import pytest

from fantasy_assistant import __main__ as cli
from fantasy_assistant import advice_log, locks, service, sleeper, week_results
from fantasy_assistant.odds_review import NO_CHANGE, POINTS, UNKNOWN
from test_service import (CLINGAN, MONDAY, MURRAY, SMITH_JR, STARTERS,  # noqa: F401
                          friday_advice, week)
from test_win_probability import R_CENTER, RIVAL_STARTERS, rival  # noqa: F401

WEEK2 = MONDAY.isoformat()
MONDAY_MORNING = datetime(2026, 11, 2, 9, 0)
SATURDAY = date(2026, 10, 31)


def save_friday_run(week, odds=True):
    """Friday noon's advice, saved; with `odds`, as if advise had also shown
    an odds call: LOCK Smith Jr.'s 14.4 in UTIL (points said PASS)."""
    team, advice = friday_advice(week)
    service.save_advice(advice)
    entries = advice_log.load()
    if odds:
        entries[-1]["win_probability"] = {
            "percent": 55, "opponent": "Rival Five", "policy": "smart",
            "odds_calls": [{"player_id": SMITH_JR, "score": 14.4, "from": "UTIL",
                            "points": "PASS", "points_slot": None, "odds": "LOCK",
                            "odds_slot": "UTIL", "points_percent": 55, "odds_percent": 58,
                            "points_given_up": -0.4, "shown": True}]}
    advice_log.save_all(entries)
    week.at(MONDAY_MORNING)
    return team


def review(team, today=MONDAY_MORNING.date(), finals=True):
    return service.review(team, service.saved_advice(), today, finals=finals)


def sleeper_totals(monkeypatch, week, theirs):
    """Give Rival Five other slot numbers on Sleeper's API (theirs: 4 numbers)."""
    monkeypatch.setattr(sleeper, "get_matchups", lambda league_id, week_no: [
        {"roster_id": 1, "matchup_id": 3, "starters": STARTERS,
         "starters_points": week.sleeper_points},
        {"roster_id": 2, "matchup_id": 3, "starters": RIVAL_STARTERS, "starters_points": theirs}])


# ---------- service.review ----------

def test_final_totals_only_for_finished_weeks_with_saved_odds(rival):
    team = save_friday_run(rival, odds=False)
    assert review(team).finals == {}                     # advice from before win probability
    team = save_friday_run(rival)
    assert review(team, today=SATURDAY).finals == {}     # week 2 isn't over
    assert list(review(team).finals) == [WEEK2]


def test_without_their_saved_locks_their_total_is_sleepers_number(rival):
    final = review(save_friday_run(rival)).finals[WEEK2]
    assert (final.opponent, final.mine, final.mine_sleeper) == ("Rival Five", 105.4, 71.4)
    assert (final.theirs_ours, final.theirs, final.theirs_is_sleepers) == (None, 71.4, True)


def test_with_their_saved_locks_their_total_is_ours(rival):
    team = save_friday_run(rival)
    locks.save(MONDAY, {"C": {"player_id": R_CENTER, "score": 30.0, "game_id": None}},
               locks.OPPONENT)
    final = review(team).finals[WEEK2]
    # Their slots get our players' box scores: Murray's 34.4, Mobley's last
    # game 25.3, the saved C lock 30.0, Smith Jr.'s 31.7.
    assert (final.theirs_ours, final.theirs_sleeper, final.theirs_is_sleepers) == (
        121.4, 71.4, False)


def test_finals_false_loads_no_opponent_and_grades_the_same(rival, monkeypatch):
    team = save_friday_run(rival)
    with_finals = review(team)
    monkeypatch.setattr(service, "opponent_team", lambda *a: pytest.fail("loaded the opponent"))
    without = review(team, finals=False)
    assert without.finals == {}
    assert [(c.player_id, c.verdict) for c in without.calls] == [
        (c.player_id, c.verdict) for c in with_finals.calls]
    [d] = without.odds
    assert (d.matchup, d.matchup_detail) == (UNKNOWN, "no final totals for this week")


def test_opponent_failing_is_a_warning_and_review_goes_on(rival, monkeypatch):
    team = save_friday_run(rival)
    def down(*a):
        raise ConnectionError("Sleeper unreachable")
    monkeypatch.setattr(service, "opponent_team", down)
    result = review(team)
    assert result.finals == {} and len(result.calls) == 3
    assert result.lineup_warnings == ["couldn't work out week 2's final totals "
                                      "(ConnectionError: Sleeper unreachable)"]


def test_odds_call_is_graded_and_waits_for_the_result(rival):
    result = review(save_friday_run(rival))
    [d] = result.odds
    assert (d.player_id, d.verdict, d.detail) == (SMITH_JR, "WRONG",
                                                 "next game 16.2 would have beaten it")
    assert d.followed == POINTS and d.given_up == 1.8
    assert d.matchup_detail == "confirm who won this week"
    assert [f.week for f in result.unconfirmed()] == [2]


def test_a_saved_answer_settles_the_week_and_grades_the_matchup(rival):
    team = save_friday_run(rival)
    week_results.save(WEEK2, "won", 105.4, 71.4, "sleeper", (110.0, 95.0))
    result = review(team)
    final = result.finals[WEEK2]
    assert (final.result, final.margin, result.unconfirmed()) == ("won", 15.0, [])
    [d] = result.odds
    assert d.matchup == NO_CHANGE
    assert d.matchup_detail == "the odds call: 14.4 instead of 16.2, margin +15.0 -> +13.2"
    [row] = result.calibration
    assert (row.low, row.forecasts, row.wins) == (50, 1, 1.0)


# ---------- The CLI question (cmd_review) ----------

class MondayDate(date):
    @classmethod
    def today(cls):
        return MONDAY_MORNING.date()


def run_review(monkeypatch, capsys, *typed):
    """cmd_review on Monday morning with these lines typed; the input ends after
    them (like a pipe). Prompts are printed without a newline, as input() does."""
    lines = iter(typed)

    def fake_input(prompt):
        print(prompt, end="")
        try:
            line = next(lines)
        except StopIteration:
            raise EOFError from None
        print(line)   # what a terminal shows after you press Enter
        return line
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(cli, "date", MondayDate)
    assert cli.cmd_review([]) == 0
    return capsys.readouterr().out


@pytest.fixture
def agreeing(rival, monkeypatch):
    """Ours (105.4 to 40.0) and Sleeper's API (71.4 to 40.0) both say you won."""
    sleeper_totals(monkeypatch, rival, [10.0, 10.0, 10.0, 10.0])
    save_friday_run(rival)
    return rival


def saved_week2():
    saved = week_results.load().get(WEEK2)
    return saved and (saved["result"], saved["app_mine"], saved["app_theirs"])


def test_tuesday_12_15_week6_no_to_the_score_isnt_a_loss(agreeing, monkeypatch, capsys):
    """12/15: "You won week 6, 239.7 to 212.3. Right? [Y/n]" asked about the
    winner and the score at once. Santiago answered n because the score was
    wrong (the Sleeper app said 274.2 to 241.1), and a loss was saved. Now the
    totals are information only, the question asks only who won, and the
    app's score is typed separately and used for the margin."""
    out = run_review(monkeypatch, capsys, "y", "274.2-241.1")
    assert "These totals are for information; the Sleeper app's final decides:" in out
    assert "Did you win week 2? [Y/n] y\n" in out
    assert "Right?" not in out
    assert saved_week2() == ("won", 274.2, 241.1)
    assert "Week 2 vs Rival Five: you won, 274.2 to 241.1 (Sleeper app)" in out
    assert "margin +33.1 -> +31.3" in out   # the app's margin, not ours (+65.4)


def test_enter_takes_the_default_and_skipping_the_score_keeps_ours(agreeing, monkeypatch,
                                                                   capsys):
    out = run_review(monkeypatch, capsys, "", "")
    assert saved_week2() == ("won", None, None)
    assert "Week 2 vs Rival Five: you won, 105.4 to 40.0 (theirs: Sleeper's number" in out
    assert "margin +65.4 -> +63.6" in out


def test_n_is_a_loss_and_a_score_that_disagrees_is_asked_again(agreeing, monkeypatch, capsys):
    out = run_review(monkeypatch, capsys, "n", "250.0-240.0", "two hundred", "240.0-250.0")
    assert "That score says you won, but you said you lost. Type your score first" in out
    assert "Please type both scores, yours first, e.g. 274.2-241.1" in out
    assert saved_week2() == ("lost", 240.0, 250.0)


def test_no_default_when_ours_and_sleepers_disagree(rival, monkeypatch, capsys):
    save_friday_run(rival)   # ours 105.4 to 71.4 (won), Sleeper's 71.4 to 71.4 (tied)
    out = run_review(monkeypatch, capsys, "", "maybe", "y", "")
    assert "Our totals and Sleeper's API don't agree on who won." in out
    assert out.count("Did you win week 2? [y/n]") == 3
    assert out.count("Please answer y or n.") == 2
    assert saved_week2() == ("won", None, None)


def test_the_end_of_piped_input_saves_nothing_and_says_so_on_its_own_line(agreeing,
                                                                          monkeypatch, capsys):
    out = run_review(monkeypatch, capsys)
    assert "Did you win week 2? [Y/n] \n  (Not answered; review will ask again next time.)" in out
    assert saved_week2() is None
    assert "Week 2 vs Rival Five: not confirmed yet" in out


def test_the_end_of_input_at_the_score_question_saves_nothing_either(agreeing, monkeypatch,
                                                                     capsys):
    out = run_review(monkeypatch, capsys, "y")
    assert "(Enter to skip): \n  (Not answered; review will ask again next time.)" in out
    assert saved_week2() is None


def test_a_confirmed_week_isnt_asked_again(agreeing, monkeypatch, capsys):
    run_review(monkeypatch, capsys, "y", "")
    out = run_review(monkeypatch, capsys)
    assert "Did you win" not in out and "Not answered" not in out


@pytest.mark.parametrize("typed, score", [
    ("274.2-241.1", (274.2, 241.1)), ("274.2 - 241.1", (274.2, 241.1)),
    ("274.2 to 241.1", (274.2, 241.1)), (" 274.2 241.1 ", (274.2, 241.1)),
    ("274-241", (274.0, 241.0)), ("274.2", None), ("you won", None), ("", None)])
def test_parse_final_score(typed, score):
    assert cli.parse_final_score(typed) == score
