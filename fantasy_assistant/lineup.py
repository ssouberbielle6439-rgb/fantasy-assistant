"""Lineup slots and the weekly lock-or-pass plan for Lock-In Mode.

How the league works (from Santiago):
  * Each starting slot ends the week with exactly one game.
  * After a game you can LOCK it (slot and player are done for the week)
    or pass. Benching a player clears his game, so the slot opens up for
    anyone on the roster who is eligible for it.
  * An unlocked slot at the end of the week keeps the last game played in it.
  * A player can fill any slot his Sleeper positions allow, and can be moved
    between starting slots before locking without losing his score.

Key modeling point: each player can only be locked ONCE per week, so each
open slot is really waiting on one player. For every available player we
compute his "week value" (the score we'd expect to lock from his remaining
games, via the lock-in math), then match players to open slots so the total
is as large as possible.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .lockin import GameForecast, value_of_waiting
from .settings import LOCK_FLOOR

# Which Sleeper positions can fill each slot type. None = anyone.
SLOT_ELIGIBILITY: dict[str, set[str] | None] = {
    "PG": {"PG"}, "SG": {"SG"}, "SF": {"SF"}, "PF": {"PF"}, "C": {"C"},
    "G": {"PG", "SG"}, "F": {"SF", "PF"}, "UTIL": None,
}


def can_fill(slot_kind: str, positions: set[str]) -> bool:
    allowed = SLOT_ELIGIBILITY.get(slot_kind)
    return allowed is None or bool(allowed & positions)


def slot_flexibility(slot_kind: str) -> int:
    """How many positions can fill a slot type: 1 for PG/SG/SF/PF/C, 2 for G/F,
    5 for UTIL (anyone). Lower means more restrictive."""
    allowed = SLOT_ELIGIBILITY.get(slot_kind)
    return 5 if allowed is None else len(allowed)


def slot_labels(starting_positions: list[str]) -> list[str]:
    """['PG', 'UTIL', 'UTIL'] -> ['PG', 'UTIL1', 'UTIL2'] so every slot has a unique name."""
    labels = []
    for kind in starting_positions:
        if starting_positions.count(kind) > 1:
            n = sum(1 for k in starting_positions[: len(labels) + 1] if k == kind)
            labels.append(f"{kind}{n}")
        else:
            labels.append(kind)
    return labels


@dataclass
class Slot:
    label: str           # unique name, e.g. "UTIL2"
    kind: str            # slot type, e.g. "UTIL"
    player_id: str | None
    score: float         # points from the last game played in this slot
    locked: bool = False
    game_id: str | None = None  # Sleeper's id for that game (None = unknown, or typed in)


@dataclass(frozen=True)
class FutureGame:
    player_id: str
    day: date
    forecast: GameForecast
    opponent: str = ""

    @property
    def expected(self) -> float:
        return self.forecast.mean * self.forecast.play_prob


def best_assignment(weights: list[list[float]]) -> list[int]:
    """Hungarian algorithm: pick one column per row to maximize the total.

    weights[i][j] = value of giving column j to row i (rows <= columns).
    Returns the chosen column for each row. This is the classic
    "assignment problem"; it runs in O(n^3), fast for a 9-slot lineup.
    """
    n_rows = len(weights)
    if n_rows == 0:
        return []
    n = max(n_rows, len(weights[0]))
    big = max((w for row in weights for w in row), default=0.0) + 1.0
    # Square cost matrix (minimize big - weight); padding costs `big`.
    cost = [[big - (weights[i][j] if i < n_rows and j < len(weights[i]) else 0.0)
             for j in range(n)] for i in range(n)]
    INF = float("inf")
    u, v = [0.0] * (n + 1), [0.0] * (n + 1)
    match, way = [0] * (n + 1), [0] * (n + 1)
    for i in range(1, n + 1):
        match[0], j0 = i, 0
        minv, used = [INF] * (n + 1), [False] * (n + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], INF, 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(n + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            match[j0] = match[j1]
            j0 = j1
    result = [0] * n
    for j in range(1, n + 1):
        result[match[j] - 1] = j - 1
    return result[:n_rows]


OWN_SLOT_BONUS = 0.01  # on a tie, a player stays in the slot he's already in
# A player whose game is on can't be benched (that clears the game), so the
# plan must keep him in a starting slot. This bonus is far bigger than any
# week value, so the matching seats those players before anyone else.
MUST_START_BONUS = 1000.0


def player_values(future: dict[date, list[FutureGame]]) -> dict[str, float]:
    """Each player's week value: the score we'd expect to end up locking from
    his remaining games if a slot is dedicated to him (lock-in math)."""
    by_player: dict[str, list[FutureGame]] = {}
    for day in sorted(future):
        for g in future[day]:
            by_player.setdefault(g.player_id, []).append(g)
    return {pid: value_of_waiting([g.forecast for g in games]) for pid, games in by_player.items()}


@dataclass
class WeekPlan:
    assignment: dict[str, str | None]   # open slot label -> planned player
    values: dict[str, float]             # player -> week value
    total: float

    def slot_value(self, label: str) -> float:
        pid = self.assignment.get(label)
        return self.values.get(pid, 0.0) if pid else 0.0


def plan_week(slots: list[Slot], values: dict[str, float],
              positions: dict[str, set[str]],
              playing_now: set[str] = frozenset()) -> WeekPlan:
    """Match available players to open slots (each player at most one slot)
    to maximize total expected points. Solved exactly with best_assignment.

    `playing_now`: starters whose game is on right now. In Sleeper they can
    still move between starting slots (keeping the game) but can't be
    benched, so each must get some open slot. A big bonus for every slot he
    can fill makes the matching seat them all first, then maximize points.
    There's always room: they're already sitting in different open slots.
    """
    open_slots = [s for s in slots if not s.locked]
    pids = [p for p, v in values.items() if v > 0 or p in playing_now]
    assignment: dict[str, str | None] = {s.label: None for s in open_slots}
    if not open_slots or not pids:
        return WeekPlan(assignment, values, 0.0)
    weights = [[(values[p] + (OWN_SLOT_BONUS if p == s.player_id else 0.0)
                 + (MUST_START_BONUS if p in playing_now else 0.0))
                if can_fill(s.kind, positions.get(p, set())) else 0.0
                for p in pids] for s in open_slots]
    total = 0.0
    for slot, j in zip(open_slots, best_assignment(weights)):
        if j < len(pids) and can_fill(slot.kind, positions.get(pids[j], set())):
            assignment[slot.label] = pids[j]
            total += values[pids[j]]
    return WeekPlan(assignment, values, total)


def alternatives(slot: Slot, plan: WeekPlan, positions: dict[str, set[str]]) -> list[str]:
    """Other available players who could fill this slot, best first."""
    return sorted((p for p, v in plan.values.items()
                   if v > 0 and p != plan.assignment.get(slot.label)
                   and can_fill(slot.kind, positions.get(p, set()))),
                  key=lambda p: plan.values[p], reverse=True)


def depth_label(slot: Slot, plan: WeekPlan, positions: dict[str, set[str]]) -> str:
    n = len(alternatives(slot, plan, positions))
    return "THIN" if n <= 1 else "DEEP" if n >= 4 else "OK"


@dataclass(frozen=True)
class LockMove:
    player_id: str
    from_label: str
    to_label: str
    score: float
    gain: float       # expected points this lock adds to the week vs passing

    @property
    def stays(self) -> bool:
        """True if he's locked in the slot he's already in."""
        return self.from_label == self.to_label


def pass_values(slots: list[Slot], values: dict[str, float]) -> dict[str, float]:
    """Week values if every score in hand is passed on.

    A player with games left gets his next game instead (it replaces his
    score), so his value is his week value. A player with no games left keeps
    his score as long as he stays in a slot, so his value is that score.
    """
    vals = dict(values)
    for s in slots:
        if not s.locked and s.player_id and s.score > 0 and s.player_id not in values:
            vals[s.player_id] = s.score
    return vals


def recommend_locks(slots: list[Slot], values: dict[str, float],
                    positions: dict[str, set[str]], floor: float = LOCK_FLOOR,
                    playing_now: set[str] = frozenset()
                    ) -> tuple[list[LockMove], list[LockMove]]:
    """Which scores in hand to lock, and in which slot.

    For each player with a finished game in an unlocked slot, try locking him
    into every open slot he's eligible for, and compare the whole lineup's
    expected points (his score + the best matching of everyone else to the
    remaining slots) against passing. Take the best lock and repeat.

    Scores under `floor` are only locked when the slot would otherwise have
    nobody left to fill it. Above the floor, the math decides. Returns
    (locks, held_back): held_back are locks the math liked but the floor
    blocked, so the user can override if they want.

    `playing_now`: starters whose game is on. Their previous score is about
    to be replaced, so it can't be locked. They can't be benched either, so a
    lock only goes into such a player's slot if he can swap into the slot
    being vacated (the straight swap, rule 5).
    """
    work = [Slot(s.label, s.kind, s.player_id, s.score, s.locked) for s in slots]
    vals = pass_values(work, values)
    in_hand = [(s.player_id, s.label, s.score) for s in work
               if not s.locked and s.player_id and s.score > 0
               and s.player_id not in playing_now]
    moves: list[LockMove] = []
    held: dict[str, LockMove] = {}
    held_rank: dict[str, tuple] = {}
    kind_of = {s.label: s.kind for s in work}
    while in_hand:
        base = plan_week(work, vals, positions, playing_now)
        best = None
        for pid, from_label, score in in_hand:
            rest = {p: v for p, v in vals.items() if p != pid}
            # A flexible slot left open is only worth something if someone else
            # still has a game that could use it.
            others_have_games = any(values.get(p, 0) > 0 for p in rest)
            for k in work:
                if k.locked or not can_fill(k.kind, positions.get(pid, set())):
                    continue
                # A player whose game is on can't be benched to make room.
                if k.player_id in playing_now and not can_fill(
                        kind_of[from_label], positions.get(k.player_id, set())):
                    continue
                k.locked = True
                # Round once and compare rounded gains everywhere. Comparing a raw
                # gain to a rounded one let floating-point noise (0.00000000000003)
                # break ties, which moved Murray from PG to G for no gain.
                gain = round(score + plan_week(work, rest, positions, playing_now).total
                             - base.total, 1)
                k.locked = False
                move = LockMove(pid, from_label, k.label, score, gain)
                # A player with no games left keeps his score anyway, so locking
                # him in his best slot is free insurance against later mistakes.
                free = pid not in values and gain > -0.05
                if gain <= 0.05 and not free:
                    continue
                nobody_else = not any(p != pid and v > 0 and can_fill(k.kind, positions.get(p, set()))
                                      for p, v in vals.items())
                # Ties (equal gains): the plan doesn't value UTIL's flexibility, so
                # prefer the most restrictive slot (PG/SG/SF/PF/C, then G/F, then
                # UTIL) to keep UTIL open, then the slot he's already in (no Sleeper
                # moves needed). The restrictive slot only wins if the move is clean
                # (the slot is empty, or its player can take the slot being vacated;
                # otherwise someone gets benched, clearing his score) and someone
                # else still has games left.
                occupant = k.player_id
                clean = occupant in (None, pid) or can_fill(kind_of[from_label],
                                                            positions.get(occupant, set()))
                tie_slot = k.kind if clean and others_have_games else kind_of[from_label]
                rank = (gain, -slot_flexibility(tie_slot), move.stays)
                if score < floor and not nobody_else:
                    if pid not in held or rank > held_rank[pid]:
                        held[pid], held_rank[pid] = move, rank
                    continue
                if best is None or rank > best_rank:
                    best, best_rank = move, rank
        if best is None:
            break
        moves.append(best)
        by_label = {k.label: k for k in work}
        dst, src = by_label[best.to_label], by_label[best.from_label]
        if dst.player_id in playing_now and dst is not src:
            src.player_id, src.score = dst.player_id, dst.score  # swapped, not benched
        dst.locked, dst.player_id, dst.score = True, best.player_id, best.score
        vals.pop(best.player_id, None)
        held.pop(best.player_id, None)
        in_hand = [h for h in in_hand if h[0] != best.player_id]
    return moves, list(held.values())


def final_scores(slots: list[Slot], values: dict[str, float], name=str) -> list[str] | None:
    """The week's final scores, once nobody who could still fill a slot has a
    game left (every remaining week value is 0). Then locking and passing are
    worth the same, so lock advice and tips would only be noise. Returns None
    while the week is still being played."""
    if any(v > 0 for v in values.values()):
        return None
    lines = ["Week's done: final scores", ""]
    for s in slots:
        who = name(s.player_id) if s.player_id else "(empty)"
        lines.append(f"  {s.label:<6} {who:<24} {s.score:6.1f}{'  locked' if s.locked else ''}")
    lines.append(f"  {'Total':<31} {sum(s.score for s in slots):6.1f}")
    return lines


def lock_order(slots: list[Slot], moves: list[LockMove],
               positions: dict[str, set[str]]) -> list[LockMove]:
    """The same locks, in an order that can be carried out in Sleeper.

    Benching a player clears his score (rule 4), so no step may bench someone
    a later step still has to lock. Each turn takes the first lock left that
    doesn't, so the order (best lock first) only changes when it has to. If
    every lock left would bench another, the first one is taken anyway.
    """
    lineup, left, ordered = slots, list(moves), []
    while left:
        seat = {s.player_id: s for s in lineup if s.player_id and not s.locked}
        occupant = {s.label: s.player_id for s in lineup}
        still_to_lock = {m.player_id for m in left}

        def benches_a_lock(m: LockMove) -> bool:
            src, other = seat.get(m.player_id), occupant[m.to_label]
            return (src is not None and other != m.player_id and other in still_to_lock
                    and not can_fill(src.kind, positions.get(other, set())))

        pick = next((m for m in left if not benches_a_lock(m)), left[0])
        left.remove(pick)
        ordered.append(pick)
        lineup, _ = apply_moves(lineup, [pick], positions)
    return ordered


def apply_moves(slots: list[Slot], moves: list[LockMove], positions: dict[str, set[str]],
                name=str) -> tuple[list[Slot], list[str]]:
    """Carry out the recommended locks, in this order (see lock_order), on a
    copy of the lineup.

    Returns the lineup afterwards and step-by-step Sleeper instructions.
    Sleeper rule: a straight swap only works if the other player is eligible
    for the slot being vacated; benching a player clears his last game.

    Each move starts from the slot its player sits in by then, not from
    `from_label` (where he started the day): an earlier lock may have swapped
    him into another slot.
    """
    after = [Slot(s.label, s.kind, s.player_id, s.score, s.locked) for s in slots]
    by_label = {s.label: s for s in after}
    being_locked = {m.player_id for m in moves}
    steps = []
    for m in moves:
        p = name(m.player_id)
        src = next((s for s in after if s.player_id == m.player_id and not s.locked),
                   by_label[m.from_label])
        dst = by_label[m.to_label]
        if src is dst:
            steps.append(f"Lock {p} in {m.to_label} ({m.score:.1f}).")
        elif dst.player_id is None:
            steps.append(f"Move {p} from {src.label} to the empty {m.to_label}, "
                         f"then lock ({m.score:.1f}).")
            src.player_id, src.score = None, 0.0
        elif can_fill(src.kind, positions.get(dst.player_id, set())):
            steps.append(f"Swap {p} ({src.label}) with {name(dst.player_id)} ({m.to_label}), "
                         f"then lock {p} in {m.to_label} ({m.score:.1f}).")
            src.player_id, src.score = dst.player_id, dst.score
        else:
            q = dst.player_id
            warn = (f" This clears his {dst.score:.1f} from his last game."
                    if dst.score > 0 and q not in being_locked else "")
            steps.append(f"{name(q)} can't play {src.label}, so bench him (or move him to another "
                         f"slot he's eligible for) first.{warn} Then move {p} from {src.label} "
                         f"to {m.to_label} and lock ({m.score:.1f}).")
            src.player_id, src.score = None, 0.0
        dst.player_id, dst.score, dst.locked = m.player_id, m.score, True
    return after, steps


def move_instructions(slots: list[Slot], moves: list[LockMove],
                      positions: dict[str, set[str]], name=str) -> list[str]:
    return apply_moves(slots, moves, positions, name)[1]


@dataclass(frozen=True)
class TodayMove:
    """Who starts in an open slot today, and how he gets there in Sleeper."""
    label: str
    player_id: str
    planned: str | None              # the player this slot waits on this week
    source: str | None               # the slot he's in now (this one = keep); None = bench
    displaced: str | None = None     # who leaves this slot to make room
    displaced_to: str | None = None  # the slot he moves to; None = bench
    cleared: float = 0.0             # the score benching him clears (rule 4)
    live: bool = False               # his game is on right now


def today_plan(slots: list[Slot], plan: WeekPlan, playing_today: set[str],
               values: dict[str, float], positions: dict[str, set[str]],
               playing_now: set[str] = frozenset()) -> list[TodayMove]:
    """Today's starter for each open slot: the planned player if he plays today,
    otherwise a spare who does (a free roll).

    Then the moves that put everyone in place. A player pushed out of his slot
    goes to an open slot left empty, if he can play it: moving between starting
    slots keeps his score (rule 5), and when that slot is the one the incoming
    player left, it's Sleeper's straight swap. Otherwise he's benched, which
    clears his score (rule 4).

    `playing_now`: starters whose game is on. The plan (plan_week) always
    seats them, so each is picked for a slot and never pushed out or benched.
    """
    playing_today = set(playing_today) | set(playing_now)
    open_slots = [s for s in slots if not s.locked]
    planned = {p for p in plan.assignment.values() if p}
    spares = sorted((p for p in playing_today if p not in planned),
                    key=lambda p: values.get(p, 0), reverse=True)
    picks: dict[str, str] = {}
    for s in open_slots:
        target = plan.assignment.get(s.label)
        if target in playing_today:
            picks[s.label] = target
            continue
        # A spare already in the slot stays, so no one moves for nothing.
        eligible = [p for p in spares if can_fill(s.kind, positions.get(p, set()))]
        spare = s.player_id if s.player_id in eligible else next(iter(eligible), None)
        if spare:
            spares.remove(spare)
            picks[s.label] = spare

    # Where everyone ends up: picked players in their slots; a slot whose
    # player was picked for another slot is left empty.
    now = {s.label: s.player_id for s in open_slots}
    after = {label: picks.get(label, None if p in picks.values() else p)
             for label, p in now.items()}
    score = {s.player_id: s.score for s in open_slots if s.player_id}
    kind = {s.label: s.kind for s in open_slots}
    pushed_out = [p for p in now.values() if p and p not in after.values()]
    for q in sorted(pushed_out, key=lambda p: score[p], reverse=True):  # biggest score first
        spot = next((label for label, p in after.items()
                     if p is None and can_fill(kind[label], positions.get(q, set()))), None)
        if spot:
            after[spot] = q
    final = {p: label for label, p in after.items() if p}
    source = {p: label for label, p in now.items() if p}

    moves = []
    for s in open_slots:
        p = picks.get(s.label)
        if not p:
            continue
        q = s.player_id if s.player_id != p else None
        to = final.get(q) if q else None
        moves.append(TodayMove(s.label, p, plan.assignment.get(s.label), source.get(p), q, to,
                               score[q] if q and to is None else 0.0, p in playing_now))
    return moves


def today_line(m: TodayMove, opponent: str, name=str) -> str:
    """One line of advise's "Today's plan for open slots"."""
    where = ("keep" if m.source == m.label else
             "from bench" if m.source is None else f"from {m.source}")
    if m.live:
        where += ", playing now"
    line = f"{m.label:<6} <- {name(m.player_id)} ({where}) {opponent}"
    if m.displaced and m.displaced_to:
        line += f"; {name(m.displaced)} moves to {m.displaced_to}"
    elif m.displaced:
        line += f"; bench {name(m.displaced)}"
        if m.cleared > 0:
            line += f" (warning: that clears his {m.cleared:.1f}, rule 4)"
    if m.player_id != m.planned:
        later = f", otherwise put {name(m.planned)} in before his game" if m.planned else ""
        line += f"\n         free roll: lock him if he goes off{later}"
    return line
