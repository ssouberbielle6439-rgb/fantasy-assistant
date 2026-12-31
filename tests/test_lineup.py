import itertools
import random
from datetime import date, datetime

from fantasy_assistant.schedule import Game, games_that_count
from fantasy_assistant.lineup import (FutureGame, LockMove, Slot, apply_moves, best_assignment, can_fill,
                                      final_scores, lock_order, move_instructions, plan_week, player_values,
                                      pass_values, recommend_locks, slot_labels, today_line, today_plan,
                                      WeekPlan)
from fantasy_assistant import locks
from fantasy_assistant.lockin import GameForecast
from fantasy_assistant.locks import parse_answer
from fantasy_assistant.settings import Settings

TUE, WED, FRI = date(2026, 10, 27), date(2026, 10, 28), date(2026, 10, 30)
STAR = GameForecast(40, 10, 0.97)
ROLE = GameForecast(20, 6, 0.97)
GUARD = GameForecast(20, 6, 0.97)  # a typical guard: 20+ on an ok night


def games(**players):
    """games(fox=[(TUE, GUARD), (WED, GUARD)]) -> future dict for player_values."""
    future = {}
    for pid, slate in players.items():
        for day, fc in slate:
            future.setdefault(day, []).append(FutureGame(pid, day, fc))
    return future


def test_slot_labels_unique():
    assert slot_labels(["PG", "G", "UTIL", "UTIL"]) == ["PG", "G", "UTIL1", "UTIL2"]


def test_eligibility():
    assert can_fill("G", {"PG"})
    assert can_fill("F", {"SF", "SG"})
    assert not can_fill("C", {"PF"})
    assert can_fill("UTIL", {"C"})


def test_assignment_matches_brute_force():
    rng = random.Random(7)
    for _ in range(200):
        rows, cols = rng.randint(1, 5), rng.randint(5, 7)
        w = [[rng.choice([0, rng.uniform(5, 40)]) for _ in range(cols)] for _ in range(rows)]
        got = sum(w[i][j] for i, j in enumerate(best_assignment(w)))
        best = max(sum(w[i][p[i]] for i in range(rows))
                   for p in itertools.permutations(range(cols), rows))
        assert abs(got - best) < 1e-9


def test_more_games_means_higher_week_value():
    vals = player_values(games(a=[(WED, ROLE)], b=[(TUE, ROLE), (WED, ROLE), (FRI, ROLE)]))
    assert vals["b"] > vals["a"]


def test_each_player_fills_only_one_slot():
    # The bug Santiago caught: one player was being counted toward several slots.
    slots = [Slot("UTIL1", "UTIL", None, 0), Slot("UTIL2", "UTIL", None, 0)]
    vals = player_values(games(wemby=[(TUE, STAR), (WED, STAR), (FRI, STAR)]))
    plan = plan_week(slots, vals, {"wemby": {"C"}})
    assert sorted(p for p in plan.assignment.values() if p) == ["wemby"]


def test_restrictive_slot_gets_the_only_eligible_player():
    slots = [Slot("UTIL", "UTIL", None, 0), Slot("PG", "PG", None, 0)]
    vals = player_values(games(guard=[(WED, ROLE)], big=[(WED, STAR)]))
    plan = plan_week(slots, vals, {"guard": {"PG"}, "big": {"C"}})
    assert plan.assignment == {"UTIL": "big", "PG": "guard"}


def test_dont_lock_white_at_15_with_guards_on_the_bench():
    # Santiago's feedback: never lock Derrick White for 15.1 when Fox and
    # Quickley can still fill guard slots this week.
    slots = [Slot("SG", "SG", "white", 15.1), Slot("G", "G", "fox", 0.0)]
    future = games(white=[(FRI, GUARD)], fox=[(TUE, GUARD), (WED, GUARD)],
                   quickley=[(WED, GUARD), (FRI, GUARD)])
    positions = {"white": {"SG", "PG"}, "fox": {"PG", "SG"}, "quickley": {"PG", "SG"}}
    moves, held = recommend_locks(slots, player_values(future), positions)
    assert moves == [] and held == []


def test_quickley_goes_to_sg_not_pg():
    # Santiago's real mistake: G is locked, Quickley (PG/SG) has 28 in the PG slot,
    # and Jamal Murray (PG only) still has a big game coming Friday.
    slots = [Slot("PG", "PG", "quickley", 28.0), Slot("SG", "SG", "white", 0.0),
             Slot("G", "G", "fox", 30.0, locked=True)]
    positions = {"quickley": {"PG", "SG"}, "white": {"SG", "PG"}, "murray": {"PG"}}
    future = games(murray=[(FRI, STAR)], white=[(WED, ROLE)], quickley=[(FRI, ROLE)])
    moves, _ = recommend_locks(slots, player_values(future), positions)
    assert [(m.player_id, m.to_label) for m in moves] == [("quickley", "SG")]


def test_lock_players_with_no_games_left_in_the_right_slot():
    # Quickley is done for the week: keeping him is free, so lock him, in SG.
    slots = [Slot("PG", "PG", "quickley", 28.0), Slot("SG", "SG", "white", 0.0)]
    positions = {"quickley": {"PG", "SG"}, "white": {"SG", "PG"}, "murray": {"PG"}}
    future = games(murray=[(FRI, STAR)], white=[(WED, ROLE)])
    moves, _ = recommend_locks(slots, player_values(future), positions)
    assert [(m.player_id, m.to_label) for m in moves] == [("quickley", "SG")]


def test_sunday_night_murray_stays_at_pg_instead_of_swapping_with_white():
    # Real lineup, Sunday 11/01 after 7pm: nobody has games left, so every lock
    # gains 0. Rounding noise used to break the tie and said "lock Murray in G",
    # which swaps White into PG for nothing (Murray was already locked at PG).
    kinds = ["PG", "SG", "G", "SF", "PF", "F", "C", "UTIL", "UTIL"]
    lineup = [("murray", 28.8), ("quickley", 24.3), ("white", 14.1), ("george", 24.8),
              ("smith", 30.1), ("mobley", 25.3), ("wemby", 44.5), ("kgeorge", 12.9),
              ("clingan", 11.4)]
    positions = {"murray": {"PG"}, "quickley": {"PG", "SG"}, "white": {"PG", "SG"},
                 "george": {"PF", "SF", "SG"}, "smith": {"C", "PF"}, "mobley": {"C", "PF"},
                 "wemby": {"C"}, "kgeorge": {"SF", "SG"}, "clingan": {"C"}}
    slots = [Slot(label, kind, pid, score)
             for label, kind, (pid, score) in zip(slot_labels(kinds), kinds, lineup)]
    moves, held = recommend_locks(slots, {}, positions)
    assert moves and all(m.from_label == m.to_label for m in moves + held)


def test_tuesday_lock_k_george_in_sf_not_util2_to_keep_util_open():
    # Tuesday 11/03: advise said lock K. George (SF/SG) in UTIL2 at 23.9. Locking
    # him in SF gives the same expected points, and Santiago's strategy is to keep
    # UTIL open and lock restrictive slots first.
    slots = [Slot("SF", "SF", "pgeorge", 0.0), Slot("UTIL1", "UTIL", "clingan", 0.0),
             Slot("UTIL2", "UTIL", "kgeorge", 23.9)]
    positions = {"kgeorge": {"SF", "SG"}, "pgeorge": {"SF", "PF"}, "clingan": {"C"}}
    future = games(kgeorge=[(FRI, ROLE)], pgeorge=[(WED, ROLE)], clingan=[(FRI, ROLE)])
    moves, _ = recommend_locks(slots, player_values(future), positions)
    assert [(m.player_id, m.to_label) for m in moves] == [("kgeorge", "SF")]
    _, steps = apply_moves(slots, moves, positions)
    assert steps == ["Swap kgeorge (UTIL2) with pgeorge (SF), then lock kgeorge in SF (23.9)."]


def test_restrictive_tie_break_never_benches_someone_to_make_room():
    # Mobley (C/PF) is done for the week, so locking him is free in F or C. C is
    # more restrictive, but Wembanyama (C only) can't move to F: he'd be benched,
    # clearing his score. So Mobley stays in F.
    slots = [Slot("F", "F", "mobley", 26.0), Slot("C", "C", "wemby", 0.0),
             Slot("UTIL", "UTIL", None, 0.0)]
    positions = {"mobley": {"C", "PF"}, "wemby": {"C"}, "smith": {"C", "PF"}}
    future = games(wemby=[(FRI, STAR)], smith=[(FRI, ROLE)])
    moves, _ = recommend_locks(slots, player_values(future), positions)
    assert [(m.player_id, m.to_label) for m in moves] == [("mobley", "F")]


def test_sunday_night_week_is_done_shows_final_scores_only():
    # Sunday 11/01 late: nobody had games left, but advise still printed 0.0-point
    # locks, "held back" lines, and the "keep UTIL open" tip.
    slots = [Slot("PG", "PG", "murray", 28.8, locked=True), Slot("UTIL2", "UTIL", "clingan", 11.4)]
    lines = final_scores(slots, {})
    assert lines[0] == "Week's done: final scores"
    assert "murray" in lines[2] and "locked" in lines[2] and "11.4" in lines[3]
    assert "40.2" in lines[-1]                                       # total
    assert final_scores(slots, {"clingan": 0.0}) is not None         # ruled out = no games
    # A bench player with a game left could still replace an open slot: keep advising.
    assert final_scores(slots, player_values(games(white=[(FRI, GUARD)]))) is None


def test_pass_when_a_star_has_games_left():
    slots = [Slot("C", "C", "wemby", 22.0)]
    future = games(wemby=[(FRI, STAR)])
    moves, _ = recommend_locks(slots, player_values(future), {"wemby": {"C"}})
    assert moves == []


def test_25_is_a_target_the_floor_is_23_then_20_on_sunday():
    # Santiago, 11/02: 25 is a target, not a minimum. Hold back only below the
    # floor (23 through Saturday, 20 on Sunday); above it, the math decides.
    assert Settings().floor_on(date(2026, 10, 31)) == 23   # Saturday
    assert Settings().floor_on(date(2026, 11, 1)) == 20    # Sunday, last day of the fantasy week
    positions = {"a": {"C"}, "b": {"C"}}
    weak_night = GameForecast(12, 4, 0.97)
    weak = player_values(games(a=[(FRI, weak_night)], b=[(FRI, weak_night)]))
    # 24 beats a weak backup: the old 25 minimum held it back, the 23 floor doesn't.
    moves, held = recommend_locks([Slot("C", "C", "a", 24.0)], weak, positions, floor=23)
    assert [m.player_id for m in moves] == ["a"] and held == []
    # 22 is under Saturday's floor -> held back; on Sunday (floor 20) -> lock.
    slots = [Slot("C", "C", "a", 22.0)]
    moves, held = recommend_locks(slots, weak, positions, floor=23)
    assert moves == [] and [h.player_id for h in held] == ["a"]
    moves, _ = recommend_locks(slots, weak, positions, floor=20)
    assert [m.player_id for m in moves] == ["a"]
    # Nobody else can fill the slot -> lock even under the floor.
    alone = player_values(games(a=[(FRI, weak_night)]))
    moves, _ = recommend_locks(slots, alone, positions, floor=23)
    assert [m.player_id for m in moves] == ["a"]


def test_parse_lock_answer():
    labels = ["PG", "F", "UTIL1", "UTIL2"]
    assert parse_answer("", labels, ["PG"]) == ["PG"]          # Enter keeps saved
    assert parse_answer("none", labels, ["PG"]) == []
    assert parse_answer("pg, util2", labels, []) == ["PG", "UTIL2"]
    assert parse_answer("PG XYZ", labels, []) is None         # typo -> ask again


def test_powershell_pipe_byte_order_mark_is_ignored():
    # Piping into advise from Windows PowerShell 5.1 prepends an invisible
    # byte-order mark; it printed "Didn't recognize that" before this fix.
    labels = ["PG", "PF", "UTIL1", "UTIL2"]
    assert parse_answer("\ufeff", labels, ["PG"]) == ["PG"]            # "" keeps saved
    assert parse_answer("\ufeffPG PF", labels, []) == ["PG", "PF"]     # slots still read
    assert parse_answer("\ufeffnone", labels, ["PG"]) == []


def test_powershell_piped_locks_keep_their_first_slot():
    # `"PG F" | python -m fantasy_assistant advise` in PowerShell 5.1 arrives as
    # "\ufeffPG F": the hidden mark made PG unknown and the saved locks were used instead.
    labels = ["PG", "F", "UTIL1", "UTIL2"]
    assert parse_answer("\ufeffPG F", labels, ["UTIL1"]) == ["PG", "F"]
    assert parse_answer("\ufeff", labels, ["UTIL1"]) == ["UTIL1"]   # piped "" keeps saved


def sunday_night_lineup():
    """Sleeper's API on Sunday 11/01: Mobley and P. George locked at 27.9 in Sleeper,
    but the matchup endpoint showed 25.3 and 24.8 for them."""
    return [Slot("PG", "PG", "murray", 28.8), Slot("SF", "SF", "george", 24.8),
            Slot("PF", "PF", "smith", 30.1), Slot("F", "F", "mobley", 25.3)]


def test_mobley_and_george_keep_their_279_locks_when_sleeper_shows_other_games():
    saved = {"F": {"player_id": "mobley", "score": 27.9},
             "SF": {"player_id": "george", "score": 27.9}}
    slots = sunday_night_lineup()
    notes = locks.disagreements(slots, saved)
    locks.lock_slots(slots, ["F", "SF"], saved, kept=True)
    by_label = {s.label: s for s in slots}
    assert by_label["F"].score == 27.9 and by_label["SF"].score == 27.9
    assert by_label["F"].locked and not by_label["PG"].locked
    assert len(notes) == 2 and "Sleeper's API now says 25.3" in notes[0] + notes[1]


def test_first_table_shows_mobleys_saved_279_not_sleepers_253():
    # The opening lineup table printed Sleeper's 25.3 for Mobley's locked F,
    # even though the saved lock (27.9) is what the app actually uses.
    saved = {"F": {"player_id": "mobley", "score": 27.9},
             "PG": {"player_id": "murray", "score": None}}  # old file: no score saved
    by_label = {s.label: s for s in sunday_night_lineup()}
    assert locks.shown(by_label["F"], saved) == ("mobley", 27.9)
    assert locks.shown(by_label["PG"], saved) == ("murray", 28.8)    # falls back to Sleeper
    assert locks.shown(by_label["PF"], saved) == ("smith", 30.1)     # not locked


def test_typed_locked_score_fixes_what_sleeper_shows():
    # Locked in Sleeper without telling the app, and the API shows the wrong game:
    # "PG PF F=27.9 SF=27.9" sets the scores by hand.
    slots = sunday_night_lineup()
    labels = [s.label for s in slots]
    answer = "﻿PG PF F=27.9 SF=27.9"
    chosen = parse_answer(answer, labels, [])
    assert chosen == ["PG", "PF", "F", "SF"]
    locks.lock_slots(slots, chosen, {}, locks.typed_scores(answer, labels))
    assert [s.score for s in slots] == [28.8, 27.9, 30.1, 27.9]
    assert locks.from_slots(slots)["F"] == {"player_id": "mobley", "score": 27.9, "game_id": None}
    assert parse_answer("F=abc", labels, []) is None


def test_saved_lock_isnt_erased_when_sleeper_shows_someone_else_there():
    # A saved lock used to be dropped without a word (and the file overwritten)
    # whenever Sleeper showed a different player in that slot. Enter now keeps
    # it, with a note; typing the slots takes Sleeper's lineup.
    saved = {"PG": {"player_id": "murray", "score": 28.8},
             "PF": {"player_id": "smith", "score": 30.1}}
    slots = [Slot("PG", "PG", "white", 14.1), Slot("PF", "PF", "smith", 31.7)]
    assert "Sleeper shows white" in locks.disagreements(slots, saved)[0]
    locks.lock_slots(slots, parse_answer("", ["PG", "PF"], list(saved)), saved, kept=True)
    assert [(s.player_id, s.score, s.locked) for s in slots] == [("murray", 28.8, True),
                                                                ("smith", 30.1, True)]
    slots = [Slot("PG", "PG", "white", 14.1), Slot("PF", "PF", "smith", 31.7)]
    locks.lock_slots(slots, ["PG", "PF"], saved)
    assert [(s.player_id, s.score) for s in slots] == [("white", 14.1), ("smith", 30.1)]


def test_lock_files_from_before_scores_were_saved_still_load(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, "STATE_DIR", tmp_path)
    (tmp_path / "locks_2026-10-26.json").write_text('{"PG": "murray"}', encoding="utf-8")
    saved = locks.load(date(2026, 10, 26))
    assert saved == {"PG": {"player_id": "murray", "score": None, "game_id": None}}
    slots = [Slot("PG", "PG", "murray", 23.4)]
    locks.lock_slots(slots, ["PG"], saved, kept=True)
    assert slots[0].score == 23.4   # no saved score -> Sleeper's number


def test_answers_typed_at_the_1942_prompt_keep_pg_pf_c():
    # The prompt shows "Enter to keep: PG, PF, C", so answers get typed like that.
    labels = ["PG", "SG", "G", "SF", "PF", "F", "C", "UTIL1", "UTIL2"]
    for answer in ["PG, PF, C", "pg pf c", "  PG   PF  C  ", "pg,pf,c", "PG,\tPF, C "]:
        assert parse_answer(answer, labels, []) == ["PG", "PF", "C"], answer
    # Only 'none' means nothing is locked; a stray comma is asked again.
    assert parse_answer(",", labels, ["PG"]) is None
    assert parse_answer(" , , ", labels, ["PG"]) is None


def ask_with(monkeypatch, answers, slots, saved):
    """Run advise's lock prompt with these typed lines; then input ends, like a pipe."""
    from fantasy_assistant.__main__ import _ask_locks

    lines = iter(answers)

    def fake_input(prompt):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError
    monkeypatch.setattr("builtins.input", fake_input)
    _ask_locks(slots, saved)
    return [s.label for s in slots if s.locked]


def locked_at_1930():
    saved = {"PG": {"player_id": "murray", "score": 28.8},
             "PF": {"player_id": "smith", "score": 30.1},
             "C": {"player_id": "wemby", "score": 44.5}}
    slots = [Slot("PG", "PG", "murray", 23.4), Slot("PF", "PF", "smith", 30.1),
             Slot("C", "C", "wemby", 44.5), Slot("UTIL1", "UTIL", "clingan", 11.4)]
    return slots, saved


def test_saved_locks_wiped_at_1942_now_need_a_yes_to_remove(monkeypatch):
    # 11/01 19:42: the first run after the merge saved no locks, wiping PG, PF, C.
    slots, saved = locked_at_1930()
    assert ask_with(monkeypatch, ["none"], slots, saved) == ["PG", "PF", "C"]   # no yes: kept
    slots, saved = locked_at_1930()
    assert ask_with(monkeypatch, ["pg pf", "no", ""], slots, saved) == ["PG", "PF", "C"]
    slots, saved = locked_at_1930()
    assert ask_with(monkeypatch, ["none", "yes"], slots, saved) == []         # confirmed
    slots, saved = locked_at_1930()
    assert ask_with(monkeypatch, ["PG PF C UTIL1"], slots, saved) == ["PG", "PF", "C", "UTIL1"]
    assert slots[0].score == 28.8    # adding a lock keeps the saved scores, no question asked


def test_swap_instructions_follow_sleeper_rule():
    slots = [Slot("PG", "PG", "quickley", 26.0), Slot("SG", "SG", "white", 15.0)]
    moves = [LockMove("quickley", "PG", "SG", 26.0, 5.0)]
    name = str.title
    steps = move_instructions(slots, moves, {"white": {"SG", "PG"}}, name)
    assert steps[0].startswith("Swap Quickley (PG) with White (SG)")
    steps = move_instructions(slots, moves, {"white": {"SG"}}, name)
    assert "can't play PG" in steps[0] and "clears his 15.0" in steps[0]


def test_harden_swap_when_both_players_get_locked_neither_is_lost():
    """Found 12/31 while testing the demo. Coward (UTIL1) is locked in G, which
    swaps Harden into UTIL1, and Harden is then locked there. The second lock
    still looked for Harden in G, so the steps said "Swap Harden (G) with
    Harden (UTIL1)" and the lineup showed Harden twice and lost Coward."""
    slots = [Slot("G", "G", "harden", 23.1), Slot("UTIL1", "UTIL", "coward", 30.9)]
    moves = [LockMove("coward", "UTIL1", "G", 30.9, 8.3),
             LockMove("harden", "G", "UTIL1", 23.1, 3.1)]
    positions = {"harden": {"PG"}, "coward": {"SG", "SF"}}
    after, steps = apply_moves(slots, moves, positions, str.title)
    assert [(s.label, s.player_id, s.score, s.locked) for s in after] == [
        ("G", "coward", 30.9, True), ("UTIL1", "harden", 23.1, True)]
    assert steps == ["Swap Coward (UTIL1) with Harden (G), then lock Coward in G (30.9).",
                     "Lock Harden in UTIL1 (23.1)."]


def test_a_later_lock_starts_from_the_slot_an_earlier_swap_moved_him_to():
    """The longer version from the same demo weeks: George's lock swaps Flagg
    from SF to F, so Flagg's own lock starts from F, not from SF (where it
    used to wipe out George, who was already locked there)."""
    slots = [Slot("PG", "PG", "shai", 0.0), Slot("SF", "SF", "flagg", 38.8),
             Slot("F", "F", "george", 28.2)]
    moves = [LockMove("george", "F", "SF", 28.2, 4.3), LockMove("flagg", "SF", "PG", 38.8, 2.5)]
    positions = {"shai": {"PG"}, "flagg": {"PG", "SG", "SF"}, "george": {"SG", "SF"}}
    after, steps = apply_moves(slots, moves, positions, str.title)
    assert [(s.label, s.player_id, s.locked) for s in after] == [
        ("PG", "flagg", True), ("SF", "george", True), ("F", None, False)]
    assert steps[1].startswith("Shai can't play F, so bench him")
    assert steps[1].endswith("Then move Flagg from F to PG and lock (38.8).")


def lamelo_and_nurkic():
    """A demo week (12/31) with four locks. In the order given, LaMelo's lock
    in UTIL2 benches Nurkic (a center can't take G), whose 20.7 is supposed to
    be locked in the last step."""
    slots = [Slot("PG", "PG", "lamelo", 27.2), Slot("G", "G", "shai", 34.8),
             Slot("UTIL1", "UTIL", "dosunmu", 11.6), Slot("UTIL2", "UTIL", "nurkic", 20.7)]
    moves = [LockMove("shai", "G", "PG", 34.8, 6.7), LockMove("lamelo", "PG", "UTIL2", 27.2, 0.0),
             LockMove("dosunmu", "UTIL1", "G", 11.6, 0.0),
             LockMove("nurkic", "UTIL2", "UTIL1", 20.7, 0.2)]
    guard = {"PG", "SG"}
    return slots, moves, {"lamelo": guard, "shai": guard, "dosunmu": guard, "nurkic": {"C"}}


def test_lamelos_lock_never_benches_nurkic_who_gets_locked_in_a_later_step():
    slots, moves, positions = lamelo_and_nurkic()
    ordered = lock_order(slots, moves, positions)
    assert sorted(ordered, key=moves.index) == moves      # the same locks, only reordered
    after, steps = apply_moves(slots, ordered, positions, str.title)
    assert [(s.label, s.player_id, s.score, s.locked) for s in after] == [
        ("PG", "shai", 34.8, True), ("G", "dosunmu", 11.6, True),
        ("UTIL1", "nurkic", 20.7, True), ("UTIL2", "lamelo", 27.2, True)]
    assert not any("bench" in step for step in steps)


def test_lock_order_stays_best_first_when_no_lock_is_in_the_way():
    slots = [Slot("G", "G", "harden", 23.1), Slot("UTIL1", "UTIL", "coward", 30.9)]
    moves = [LockMove("coward", "UTIL1", "G", 30.9, 8.3),
             LockMove("harden", "G", "UTIL1", 23.1, 3.1)]
    assert lock_order(slots, moves, {"harden": {"PG"}, "coward": {"SG", "SF"}}) == moves


# ---------- Today's plan: where each player comes from ----------

def todays_lineup():
    """Open slots on a game day: K. George (SF) and Smith Jr. (PF) hold scores,
    Fox (G) holds 13.3, UTIL2 is empty. P. George and Marshall are on the bench."""
    return [Slot("G", "G", "fox", 13.3), Slot("SF", "SF", "kgeorge", 19.5),
            Slot("PF", "PF", "smith", 17.0), Slot("UTIL2", "UTIL", None, 0.0),
            Slot("C", "C", "clingan", 38.6, locked=True)]


TODAY_POSITIONS = {"fox": {"PG"}, "kgeorge": {"SF", "SG"}, "smith": {"PF", "C"},
                   "pgeorge": {"SG", "SF", "PF"}, "marshall": {"SF", "PF"}}


def plan_for_today(slots, assignment, playing, values, positions=TODAY_POSITIONS):
    plan = WeekPlan(assignment, values, sum(values.values()))
    moves = today_plan(slots, plan, playing, values, positions)
    return [today_line(m, "vs NYK") for m in moves]


def test_todays_plan_says_where_each_player_comes_from_and_who_gets_benched():
    # G waits on P. George (plays today, from the bench); PF on Smith (already
    # there); SF on K. George (no game today), so Marshall gets a free roll.
    # Fox and K. George are both pushed out, and only UTIL2 is left open: the
    # bigger score (K. George's 19.5) moves there and keeps it; benching Fox
    # clears his 13.3.
    lines = plan_for_today(
        todays_lineup(),
        {"G": "pgeorge", "SF": "kgeorge", "PF": "smith", "UTIL2": None},
        {"pgeorge", "smith", "marshall"},
        {"pgeorge": 26.0, "kgeorge": 20.7, "smith": 19.2, "marshall": 15.0})
    assert lines == [
        "G      <- pgeorge (from bench) vs NYK; bench fox (warning: that clears his 13.3, "
        "rule 4)",
        "SF     <- marshall (from bench) vs NYK; kgeorge moves to UTIL2\n         free roll: "
        "lock him if he goes off, otherwise put kgeorge in before his game",
        "PF     <- smith (keep) vs NYK",
    ]


def test_todays_plan_swaps_only_when_the_pushed_out_player_can_play_the_slot_left_open():
    # Marshall (SF/PF) is a spare in PF and gets the free roll in SF. PF is left
    # open (Smith Jr. plays tomorrow; Marshall was only keeping it warm).
    slots = [Slot("SF", "SF", "kgeorge", 19.5), Slot("PF", "PF", "marshall", 0.0)]
    values = {"kgeorge": 20.7, "smith": 19.2, "marshall": 15.0}
    plan = {"SF": "kgeorge", "PF": "smith"}
    # K. George (SF/SG) can't play PF, so a straight swap doesn't work (rule 5).
    [sf] = plan_for_today(slots, plan, {"marshall"}, values)
    assert sf.startswith("SF     <- marshall (from PF) vs NYK; bench kgeorge (warning: "
                         "that clears his 19.5, rule 4)")
    # A pushed-out player who can play PF swaps into it and keeps his score.
    forward = dict(TODAY_POSITIONS, kgeorge={"SF", "PF"})
    [sf] = plan_for_today(slots, plan, {"marshall"}, values, forward)
    assert sf.startswith("SF     <- marshall (from PF) vs NYK; kgeorge moves to PF\n")


def test_todays_plan_keeps_a_spare_who_is_already_in_the_slot():
    # Marshall is already in UTIL2 and plays today: he stays rather than being
    # swapped for another spare.
    slots = [Slot("UTIL2", "UTIL", "marshall", 0.0)]
    [line] = plan_for_today(slots, {"UTIL2": "kgeorge"}, {"marshall", "pgeorge"},
                            {"kgeorge": 20.7, "pgeorge": 26.0, "marshall": 15.0})
    assert line.startswith("UTIL2  <- marshall (keep) vs NYK\n")


# ---------- Playing now: a starter whose game is on ----------

WED_1118, FRI_1120 = date(2026, 11, 18), date(2026, 11, 20)
LIVE_POSITIONS = {"smith": {"PF", "C"}, "marshall": {"SF", "PF"}}


def test_wednesday_11_18_smith_jr_in_2nd_quarter_stays_in_f_no_free_roll_for_marshall():
    # 7:46pm: Smith Jr. (F) is in the 2nd quarter; his previous game was 15.7.
    # Marshall is on the bench with a game later tonight. Smith's live game
    # counts like one still to come: when it ends, F takes its score.
    hou = {WED_1118: Game("1", WED_1118, "HOU", "NYK"), FRI_1120: Game("2", FRI_1120, "BOS", "HOU")}
    at_746 = datetime(2026, 11, 18, 19, 46)
    slate, is_live = games_that_count(hou, "HOU", at_746, {"HOU": "in_game"}, starting=True)
    assert is_live and sorted(slate) == [WED_1118, FRI_1120]
    # On the bench his live game wouldn't count, so only Friday's is left.
    slate, is_live = games_that_count(hou, "HOU", at_746, {"HOU": "in_game"}, starting=False)
    assert not is_live and sorted(slate) == [FRI_1120]

    slots = [Slot("F", "F", "smith", 15.7), Slot("C", "C", "clingan", 38.6, locked=True)]
    future = games(smith=[(WED_1118, ROLE), (FRI_1120, ROLE)], marshall=[(WED_1118, ROLE)])
    values = player_values(future)
    live = {"smith"}

    # His 15.7 is about to be replaced, so it can't be locked (or held back).
    moves, held = recommend_locks(slots, values, LIVE_POSITIONS, playing_now=live)
    assert moves == [] and held == []

    # F waits on Smith, and its value counts tonight's game plus Friday's.
    plan = plan_week(slots, pass_values(slots, values), LIVE_POSITIONS, live)
    assert plan.assignment == {"F": "smith"}
    assert plan.slot_value("F") > player_values(games(smith=[(FRI_1120, ROLE)]))["smith"]

    # Today: Smith stays in F; no free roll for Marshall, no "put Smith back".
    moves = today_plan(slots, plan, {"marshall"}, values, LIVE_POSITIONS, live)
    assert [today_line(m, "vs NYK") for m in moves] == ["F      <- smith (keep, playing now) vs NYK"]


def test_playing_now_player_can_move_between_slots_but_is_never_benched():
    # Smith Jr. (PF/C) is playing in PF; C is empty. Marshall (SF/PF) plays
    # tonight and the plan wants him in PF, so Smith moves to C and keeps his
    # live game (rule 5) instead of going to the bench (which would clear it).
    slots = [Slot("PF", "PF", "smith", 15.7), Slot("C", "C", None, 0.0)]
    values = {"smith": 22.0, "marshall": 25.0}
    plan = plan_week(slots, values, LIVE_POSITIONS, {"smith"})
    assert plan.assignment == {"PF": "marshall", "C": "smith"}
    moves = today_plan(slots, plan, {"marshall"}, values, LIVE_POSITIONS, {"smith"})
    assert [today_line(m, "vs NYK") for m in moves] == [
        "PF     <- marshall (from bench) vs NYK; smith moves to C",
        "C      <- smith (from PF, playing now) vs NYK",
    ]


def test_playing_now_player_must_keep_a_slot_even_when_a_bench_player_is_worth_more():
    # PF is the only open slot Smith Jr. can play. Marshall's week is worth
    # more, but Smith can't be benched while his game is on, so PF waits on him.
    slots = [Slot("PF", "PF", "smith", 15.7)]
    plan = plan_week(slots, {"smith": 18.0, "marshall": 25.0}, LIVE_POSITIONS, {"smith"})
    assert plan.assignment == {"PF": "smith"}
    assert plan.total == 18.0


def test_lock_never_benches_a_player_whose_game_is_on():
    # Marshall (SF/PF) has 30.0 in SF and no games left. Locking him in PF
    # would free SF for K. George (SF only), but Smith Jr. (PF only) is playing
    # in PF and can't take SF, so he'd be benched mid-game. Lock him in SF.
    slots = [Slot("SF", "SF", "marshall", 30.0), Slot("PF", "PF", "smith", 15.7)]
    positions = {"marshall": {"SF", "PF"}, "smith": {"PF"}, "kgeorge": {"SF"}}
    values = {"smith": 20.0, "kgeorge": 28.0}
    moves, _ = recommend_locks(slots, values, positions, playing_now={"smith"})
    assert [(m.player_id, m.from_label, m.to_label) for m in moves] == [("marshall", "SF", "SF")]
    # Without the rule, the plan would have benched him for the bigger total.
    moves, _ = recommend_locks(slots, values, positions)
    assert [(m.player_id, m.to_label) for m in moves] == [("marshall", "PF")]
