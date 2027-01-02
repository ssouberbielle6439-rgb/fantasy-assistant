"""The browser demo: whole weeks played on the real players file (demo/players.json)."""

import importlib.util
import json
import random
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from fantasy_assistant import demo, winprob
from fantasy_assistant.lineup import can_fill
from fantasy_assistant.profile import PlayerProfile
from fantasy_assistant.schedule import Game

ROOT = Path(__file__).resolve().parent.parent
DATA = json.loads((ROOT / "demo" / "players.json").read_text(encoding="utf-8"))
WEEKS = 200   # each one plays both teams' whole week


def play(week):
    while not week.finished:
        week.play_night()
    return week


# ---------- Hundreds of random weeks ----------

@pytest.fixture(scope="module")
def played_weeks():
    """Random weeks, with the lineups after each night. The opening odds use 100
    simulated weeks; after that 1, since these tests check the lineups and locks."""
    weeks = []
    for seed in range(WEEKS):
        week = demo.deal_week(DATA, random.Random(seed), sims=100)
        week.sims = 1
        after_each_night = []
        while not week.finished:
            week.play_night()
            after_each_night.append([[(s.label, s.kind, s.player_id, s.score, s.locked)
                                      for s in team.slots] for team in (week.mine, week.theirs)])
        weeks.append((week, after_each_night))
    return weeks


def test_no_demo_week_ends_with_an_empty_slot(played_weeks):
    # 18 of 200 weeks did in the first version (12/31): a player benched to make
    # room for a lock never came back, and some locks came in the wrong order.
    for week, _ in played_weeks:
        for team in (week.mine, week.theirs):
            assert {s.player_id for s in team.slots} == set(team.players)


def test_nobody_is_ever_in_two_slots_or_in_a_slot_he_cant_play(played_weeks):
    for week, nights in played_weeks:
        for lineups in nights:
            for team, slots in zip((week.mine, week.theirs), lineups):
                seated = [pid for _, _, pid, _, _ in slots if pid]
                assert len(seated) == len(set(seated))
                assert all(can_fill(kind, team.positions[pid]) for _, kind, pid, _, _ in slots if pid)


def test_a_locked_slot_never_changes_again(played_weeks):
    for _, nights in played_weeks:
        for tonight, tomorrow in zip(nights, nights[1:]):
            for before, after in zip(tonight, tomorrow):
                assert all(new == old for old, new in zip(before, after) if old[-1])


def test_every_final_score_is_a_game_he_really_played(played_weeks):
    """A locked slot holds the score from the night he was locked; an open one
    holds his last game of the week (0 if he sat it out)."""
    for week, _ in played_weeks:
        for team, calls in ((week.mine, [n.mine for n in week.nights]),
                            (week.theirs, [n.theirs for n in week.nights])):
            locked = {c.player.id: c.score for night in calls for c in night if c.verdict == demo.LOCK}
            for s in team.slots:
                last = team.games[s.player_id][-1]
                expected = (locked[s.player_id] if s.locked else
                            week.scores[s.player_id, last.day] or 0.0)
                assert s.score == expected


def test_every_call_names_the_slot_he_sits_in_after_tonights_moves(played_weeks):
    benched = 0
    for week, nights in played_weeks:
        for night, lineups in zip(week.nights, nights):
            for calls, slots in zip((night.mine, night.theirs), lineups):
                sits_in = {pid: label for label, _, pid, _, _ in slots if pid}
                for c in calls:
                    assert c.slot == sits_in.get(c.player.id, demo.BENCH)
                    if c.slot == demo.BENCH:
                        assert c.verdict == demo.WAIT and not c.final   # he still has a game
                        benched += 1
    assert benched   # it does happen, so the bench case above was really checked


def test_everyone_who_plays_gets_a_call_and_the_reason_fits_it(played_weeks):
    seen = set()
    for week, _ in played_weeks:
        for night in week.nights:
            for team, calls in ((week.mine, night.mine), (week.theirs, night.theirs)):
                called = {c.player.id for c in calls}
                locked_before = {c.player.id for n in week.nights if n.day < night.day
                                 for c in (n.mine if team is week.mine else n.theirs)
                                 if c.verdict == demo.LOCK}
                playing = {pid for pid, games in team.games.items()
                           if any(g.day == night.day for g in games)}
                assert playing - locked_before <= called
                for c in calls:
                    assert c.verdict in (demo.LOCK, demo.WAIT)
                    if c.score is None:
                        assert c.verdict == demo.WAIT and "sat out" in c.reason
                    if " beats the " in c.reason:
                        # "31.4 beats the 26.2 we'd expect from waiting"
                        score, waiting = c.reason.split(" beats the ")
                        assert float(score) >= float(waiting.split()[0])
                    if c.verdict == demo.LOCK:
                        assert "beats the" in c.reason or "last game" in c.reason
                    seen.add((c.verdict, c.final, c.score is None))
    # Every kind of call came up, so the checks above really ran on all of them.
    assert seen == {("LOCK", False, False), ("LOCK", True, False), ("WAIT", False, False),
                    ("WAIT", True, False), ("WAIT", False, True), ("WAIT", True, True)}


# ---------- The calls, on made-up nights ----------

def one_night(scores: dict[str, float | None], night: int = 0):
    """A dealt week with chosen scores for my players' games on one night."""
    week = demo.deal_week(DATA, random.Random(3), sims=1)
    for _ in range(night):
        week.play_night()
    day = week.days[night]
    pids = [pid for pid, games in week.mine.games.items() if any(g.day == day for g in games)]
    for pid, score in zip(pids, scores):
        week.scores[pid, day] = score
    return pids, {c.player.id: c for c in week.play_night().mine}


def test_big_monday_is_locked_a_bad_one_waits_and_a_night_off_has_no_score():
    pids, calls = one_night([60.0, 5.0, None])
    big, bad, out = (calls[p] for p in pids[:3])
    assert big.verdict == demo.LOCK and big.reason.startswith("60.0 beats the ")
    assert bad.verdict == demo.WAIT and bad.reason.startswith("5.0 is less than the ")
    assert out.verdict == demo.WAIT and out.reason.startswith("He sat out, so there's no score")


def test_a_score_under_the_floor_says_so():
    """18.0 beats waiting for a player averaging 10, but it's under 23."""
    data = {**DATA, "players": [{**p, "average": 10.0, "swing": 4.0} for p in DATA["players"]]}
    week = demo.deal_week(data, random.Random(3), sims=1)
    day = week.days[0]
    for pid, d in week.scores:
        if d == day:
            week.scores[pid, d] = 18.0
    calls = week.play_night().mine
    assert calls and all(c.verdict == demo.WAIT for c in calls)
    assert all("under tonight's 23-point minimum" in c.reason for c in calls)


def test_week_4846_boozer_shows_util2_after_ware_is_locked_in_pf():
    # Found 12/31: Boozer's call still said PF, the slot he had before the swap.
    week = demo.new_week(DATA, 4846)
    calls = {c.player.name: c for c in week.play_night().mine}
    assert (calls["Kel'el Ware"].verdict, calls["Kel'el Ware"].slot) == (demo.LOCK, "PF")
    assert (calls["Cameron Boozer"].verdict, calls["Cameron Boozer"].slot) == (demo.WAIT, "UTIL2")


def test_page_shows_final_for_anyone_with_no_games_left(played_weeks):
    seen = set()
    for week, _ in played_weeks:
        page = week.to_dict()
        for side in ("mine", "theirs"):
            last_call = {}   # player -> (what the page showed, whether that was his last game)
            for shown, night in zip(page["nights"], week.nights):
                for c, call in zip(shown[side], getattr(night, side)):
                    assert c["verdict"] == (demo.FINAL if call.final else call.verdict)
                    last_call[c["name"]] = c["verdict"]
            # The lineup agrees with his last call, so a midweek lock still says LOCK on Sunday.
            for s in page[side]["slots"]:
                assert s["status"] == last_call[s["player"]["name"]]
                seen.add(s["status"])
    assert seen == {demo.LOCK, demo.FINAL}


# ---------- The odds and the deal ----------

@pytest.mark.parametrize("seed", range(5))
def test_new_teams_start_as_a_fair_matchup(seed):
    week = demo.new_week(DATA, seed, sims=300)
    assert 35 <= week.opening <= 65
    assert not set(week.mine.players) & set(week.theirs.players)
    assert len(week.mine.players) == len(week.theirs.players) == 9


def test_sunday_ends_at_100_or_0_and_the_changes_add_up():
    week = play(demo.new_week(DATA, 1, sims=300))
    mine, theirs = week.mine.total(), week.theirs.total()
    assert week.result == ("win" if mine > theirs else "loss")
    assert week.nights[-1].percent == (100 if mine > theirs else 0)
    assert week.opening + sum(n.change for n in week.nights) == week.nights[-1].percent
    with pytest.raises(ValueError):
        week.play_night()


def test_the_same_seed_plays_the_same_week():
    one, two = (play(demo.new_week(DATA, 7, sims=200)).to_dict() for _ in range(2))
    assert one == two
    assert play(demo.new_week(DATA, 8, sims=200)).to_dict() != one


def test_the_opening_odds_are_honest(played_weeks):
    """Over many weeks, the average opening win probability should be close to
    how often my team really wins (200 weeks: within 3 standard errors, 11 points)."""
    expected = sum(week.opening for week, _ in played_weeks) / WEEKS
    won = 100 * sum(week.result == "win" for week, _ in played_weeks) / WEEKS
    assert abs(expected - won) < 11


def test_the_page_gets_plain_json():
    week = demo.new_week(DATA, 2, sims=100)
    before = json.loads(json.dumps(week.to_dict()))
    assert before["nights"] == [] and before["result"] is None
    assert [d["name"] for d in before["days"]][::6] == ["Monday", "Sunday"]
    assert all(not s["player"]["played"] for s in before["mine"]["slots"])
    after = json.loads(json.dumps(play(week).to_dict()))
    assert len(after["nights"]) == 7 and after["result"] in ("win", "loss", "tie")
    assert after["mine"]["bench"] == [] and after["mine"]["total"] == week.mine.total()


# ---------- What the browser loads ----------

def test_page_loads_exactly_the_engine_files_the_demo_imports():
    script = (ROOT / "demo" / "demo.js").read_text(encoding="utf-8")
    listed = re.search(r"ENGINE_FILES = \[(.*?)\]", script, re.DOTALL).group(1)
    assert set(re.findall(r'"(.+?)"', listed)) == {
        "__init__.py", "demo.py", "lineup.py", "lockin.py", "settings.py", "winprob.py"}
    # Without this file GitHub Pages leaves out __init__.py (the name starts with _).
    assert (ROOT / ".nojekyll").exists()


def test_page_states_the_real_number_of_simulated_weeks():
    page = " ".join((ROOT / "demo" / "index.html").read_text(encoding="utf-8").split())
    assert (f"{demo.SIMULATIONS:,} simulated weeks per night, accurate to about 2 points; "
            f"the full app uses {winprob.SIMULATIONS:,}.") in page


def test_demo_needs_only_the_standard_library_and_the_engine():
    """Pyodide has no requests, dotenv or nba_api unless the page downloads them."""
    code = ("import sys; before = set(sys.modules); import fantasy_assistant.demo; "
            "print(*sorted({m if m.startswith('fantasy_assistant') else m.split('.')[0] "
            "for m in set(sys.modules) - before}))")
    loaded = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    ours = {m for m in loaded if m.startswith("fantasy_assistant")}
    assert ours == {"fantasy_assistant"} | {f"fantasy_assistant.{m}" for m in
                                            ("demo", "lineup", "lockin", "settings", "winprob")}
    assert set(loaded) - ours <= set(sys.stdlib_module_names)


# ---------- The players file ----------

def test_players_file_has_only_nba_facts():
    assert set(DATA) == {"made_on", "days", "games", "players"}
    assert all(set(p) == {"id", "name", "team", "positions", "average", "swing"}
               for p in DATA["players"])
    assert len(DATA["players"]) >= 40
    assert {p["team"] for p in DATA["players"]} == set(DATA["games"])
    assert all(p["average"] >= 18 for p in DATA["players"])


def test_demo_data_keeps_good_players_on_teams_that_play_that_week():
    spec = importlib.util.spec_from_file_location("build_demo_players",
                                                  ROOT / "scripts" / "build_demo_players.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    def player(name, team, average):
        record = {"full_name": name, "team": team, "fantasy_positions": ["SG", "PG"],
                  "injury_status": "Out"}
        return name.lower(), record, PlayerProfile(name, 25, average, 8.0, 0.9)

    monday = date(2026, 12, 14)
    games = [Game("1", monday, "NYK", "BOS"), Game("2", date(2026, 12, 21), "MIA", "BOS")]
    data = script.demo_data([player("Star", "NY", 30.0), player("Reserve", "BOS", 17.9),
                             player("Resting", "MIA", 25.0), player("Free", None, 25.0)],
                            games, monday, date(2026, 12, 31))
    assert data["players"] == [{"id": "star", "name": "Star", "team": "NYK",
                                "positions": ["PG", "SG"], "average": 30.0, "swing": 8.0}]
    assert data["games"] == {"NYK": {"2026-12-14": "vs BOS"}}
    assert data["days"][0] == "2026-12-14" and data["days"][-1] == "2026-12-20"
