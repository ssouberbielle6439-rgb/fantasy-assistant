"""The demo week: two random teams play Monday to Sunday, and the engine
decides what to lock each night. No Sleeper account and no downloads.

The web page (demo/) runs this file inside the visitor's browser with Pyodide,
so it may only import the standard library and the engine files that do the
same: lineup, lockin, settings and winprob (a test checks this).

One week:

  1. new_week deals 9 real players to each team and re-deals until the opening
     win probability is between 35% and 65%, so the week is worth watching.
  2. Every game's score is drawn once, at the start, with the simulation's own
     draw (winprob.draw_week): his average, his swing and a 3% chance he sits
     out. The locks can't change what a player scores.
  3. Each play_night() does what advise does on a real night, for both teams:
       * lineup.today_plan puts tonight's players in the open slots;
       * their scores come in, replacing the slot's old score;
       * recommend_locks picks the locks, using the default target and floors;
       * the rest of the week is simulated for the new win probability.

Both teams always follow the app's advice; the visitor only watches. There's
no bench at the start, so a lock costs nothing but that player's own later
games, which keeps the one-line reasons simple.

Left out: injuries (everyone is healthy) and the 25-point target label.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import winprob
from .lineup import (FutureGame, LockMove, Slot, apply_moves, best_assignment, can_fill,
                     lock_order, pass_values, plan_week, player_values, recommend_locks,
                     slot_labels, today_plan)
from .lockin import GameForecast
from .settings import PLAY_CHANCE, Settings

STARTING_SLOTS = ["PG", "SG", "G", "SF", "PF", "F", "C", "UTIL", "UTIL"]
SIMULATIONS = 2_000        # about +-2 percentage points; advise uses 10,000
QUICK_SIMULATIONS = 300    # a first look at each deal, so lopsided ones are dropped fast
FAIR_ODDS = (35, 65)       # re-deal until the opening win probability is in this range
MAX_DEALS = 60             # then take the last deal anyway (about 4 in 10 deals are fair)
REAL_WEEK = -1             # the simulated weeks are numbered from 0, so the week that's
                           # actually played is never one of the weeks we simulated
CHANCE_TO_PLAY = PLAY_CHANCE[None][0]   # a healthy player's chance to play

LOCK, WAIT = "LOCK", "WAIT"
FINAL = "FINAL"            # what the page shows instead once he has no games left
BENCH = "Bench"
ONE_DAY = timedelta(days=1)


@dataclass(frozen=True)
class DemoPlayer:
    id: str
    name: str
    team: str
    positions: frozenset[str]
    average: float
    swing: float


@dataclass(frozen=True)
class Call:
    """The app's call on one player tonight."""
    player: DemoPlayer
    opponent: str | None    # tonight's game ("vs BOS"); None: an earlier score, locked tonight
    score: float | None     # None: he sat out
    verdict: str            # LOCK or WAIT
    slot: str               # where he sits after tonight's moves (or BENCH)
    reason: str
    final: bool             # he has no games left, so there's nothing left to wait for


def _count(n: int, thing: str) -> str:
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


class DemoTeam:
    """One team's week: its lineup, and what the app does with it each night."""

    def __init__(self, players: list[DemoPlayer], slots: list[Slot],
                 games: dict[str, list[FutureGame]]):
        self.players = {p.id: p for p in players}
        self.positions = {p.id: set(p.positions) for p in players}
        self.slots = slots
        self.games = games                             # player -> all his games this week
        self.last_game: dict[str, float | None] = {}   # player -> his latest score (None: sat out)
        self.final: set[str] = set()                   # players whose last game filled their slot

    # ---------- What's left ----------

    def games_left(self, first_day: date) -> dict[str, list[FutureGame]]:
        """Games from `first_day` on, for players who aren't locked in yet."""
        locked = {s.player_id for s in self.slots if s.locked}
        left = {pid: [g for g in games if g.day >= first_day]
                for pid, games in self.games.items() if pid not in locked}
        return {pid: games for pid, games in left.items() if games}

    @staticmethod
    def week_values(games_left: dict[str, list[FutureGame]]) -> dict[str, float]:
        by_day: dict[date, list[FutureGame]] = {}
        for games in games_left.values():
            for g in games:
                by_day.setdefault(g.day, []).append(g)
        return player_values(by_day)

    def week_after(self, day: date) -> tuple[winprob.TeamWeek, dict[str, list[FutureGame]]]:
        """(the plan for the days after `day`, the games it can use), for the simulation."""
        left = self.games_left(day + ONE_DAY)
        return winprob.planned_week(self.slots, self.week_values(left), left,
                                    self.positions), left

    def total(self) -> float:
        return round(sum(s.score for s in self.slots), 1)

    # ---------- One night ----------

    def start_tonights_players(self, day: date) -> dict[str, FutureGame]:
        """Put tonight's players in the open slots (lineup.today_plan), then
        return tonight's games of everyone who's starting.

        This is what brings back a player who was benched to make room for a
        lock: his next game replaces his score anyway, so he only needs a slot
        again by the time he plays.
        """
        left = self.games_left(day)
        values = self.week_values(left)
        tonight = {pid: games[0] for pid, games in left.items() if games[0].day == day}
        plan = plan_week(self.slots, pass_values(self.slots, values), self.positions)
        moves = today_plan(self.slots, plan, set(tonight), values, self.positions)

        starts = {m.label: m.player_id for m in moves}
        moved_to = {m.displaced_to: m.displaced for m in moves if m.displaced_to}
        score = {s.player_id: s.score for s in self.slots if s.player_id}
        after = []
        for s in self.slots:
            if s.locked:
                after.append(s)
                continue
            pid = starts.get(s.label) or moved_to.get(s.label)
            if pid is None and s.player_id not in starts.values():
                pid = s.player_id              # not playing tonight: he stays put
            # A move between starting slots keeps his score; the bench clears it.
            after.append(Slot(s.label, s.kind, pid, score.get(pid, 0.0) if pid else 0.0))
        self.slots = after
        starting = {s.player_id for s in self.slots if not s.locked}
        return {pid: g for pid, g in tonight.items() if pid in starting}

    def finish_games(self, scores: dict[str, float | None]) -> None:
        """Tonight's scores replace the old ones; a game sat out is 0 (rule 3)."""
        for s in self.slots:
            if not s.locked and s.player_id in scores:
                s.score = scores[s.player_id] or 0.0
        self.last_game.update(scores)

    def make_calls(self, day: date, floor: float, tonight: dict[str, FutureGame]) -> list[Call]:
        """Lock what the engine says to lock, and explain the call on every
        player who played tonight (plus any earlier score locked now)."""
        left = self.games_left(day + ONE_DAY)
        values = self.week_values(left)
        before = {s.player_id: s for s in self.slots if s.player_id and not s.locked}
        moves, held = recommend_locks(self.slots, values, self.positions, floor)
        moves = lock_order(self.slots, moves, self.positions)
        self.slots, _ = apply_moves(self.slots, moves, self.positions)

        self.final |= {pid for pid in before if pid not in left}

        locks = {m.player_id: m for m in moves}
        held_back = {m.player_id for m in held}
        # Someone else's lock can move a waiting player to another slot, so look
        # up where he sits now, not where he sat when his game started.
        now_in = {s.player_id: s.label for s in self.slots}
        return [self._call(pid, now_in.get(pid, BENCH), locks.get(pid), pid in held_back, floor,
                           values.get(pid, 0.0), len(left.get(pid, [])), tonight.get(pid))
                for pid in before if pid in tonight or pid in locks]

    def _call(self, pid: str, slot: str, lock: LockMove | None, held: bool, floor: float,
              waiting: float, games: int, game: FutureGame | None) -> Call:
        """The verdict on one score and the reason for it.

        `waiting`: what his own later games are worth (lockin.value_of_waiting).
        """
        score = self.last_game.get(pid)
        more = _count(games, "more game")
        if lock:
            if not games:
                reason = f"That was his last game this week, so his {score:.1f} counts."
            else:
                reason = f"{score:.1f} beats the {waiting:.1f} we'd expect from waiting ({more})."
                if score < floor:
                    reason += f" It's under tonight's {floor:g}-point minimum, but nobody else " \
                              f"can fill the slot."
        elif score is None:
            reason = (f"He sat out, so there's no score to lock. He has {more}." if games else
                      "He sat out his last game this week, so this slot gets 0.")
        elif not games:
            reason = f"No games left to wait for, so his {score:.1f} stays in the slot."
        elif held:
            reason = (f"{score:.1f} beats the {waiting:.1f} we'd expect from waiting, but it's under "
                      f"tonight's {floor:g}-point minimum for a lock. He has {more}.")
        elif score < waiting:
            reason = f"{score:.1f} is less than the {waiting:.1f} we'd expect from waiting ({more})."
        else:
            reason = f"{score:.1f} is about what we'd expect from waiting ({more}), so keep the " \
                     f"chance of a bigger one."
        return Call(self.players[pid], game.opponent if game else None, score,
                    LOCK if lock else WAIT, slot, reason, not games)


@dataclass(frozen=True)
class Night:
    """What happened on one night."""
    day: date
    mine: list[Call]
    theirs: list[Call]
    percent: int            # win probability after tonight's locks
    change: int             # vs. the night before, from the rounded percents


@dataclass
class DemoWeek:
    """A matchup in progress. play_night() plays the next day."""
    days: list[date]
    mine: DemoTeam
    theirs: DemoTeam
    seed: int
    sims: int = SIMULATIONS
    settings: Settings = field(default_factory=Settings)
    nights: list[Night] = field(default_factory=list)

    def __post_init__(self):
        games = {**self.mine.games, **self.theirs.games}
        self.last_day = max(g.day for gs in games.values() for g in gs)
        # The real week: every game's score, drawn the way the simulation draws it.
        order = winprob.game_order(games)
        drawn = winprob.draw_week(order, self.seed, REAL_WEEK)
        self.scores = {(pid, g.day): None if x is None else round(x, 1)
                       for pid, gs in order for g, x in zip(gs, drawn[pid])}
        self.opening = self._opening_percent()

    @property
    def finished(self) -> bool:
        return len(self.nights) == len(self.days)

    @property
    def result(self) -> str | None:
        """'win', 'loss' or 'tie' once Sunday is played."""
        return self._outcome() if self.finished else None

    def _outcome(self) -> str:
        mine, theirs = self.mine.total(), self.theirs.total()
        return "win" if mine > theirs else "loss" if mine < theirs else "tie"

    def play_night(self) -> Night:
        if self.finished:
            raise ValueError("the week is over; deal new teams")
        day = self.days[len(self.nights)]
        floor = self.settings.floor_on(day, self.last_day)
        calls = []
        for team in (self.mine, self.theirs):
            tonight = team.start_tonights_players(day)
            team.finish_games({pid: self.scores[pid, day] for pid in tonight})
            calls.append(team.make_calls(day, floor, tonight))
        before = self.nights[-1].percent if self.nights else self.opening
        percent = ({"win": 100, "loss": 0, "tie": 50}[self._outcome()] if day == self.days[-1]
                   else self._win_percent(day))
        night = Night(day, *calls, percent, percent - before)
        self.nights.append(night)
        return night

    def _opening_percent(self) -> int:
        """The win probability before any game is played."""
        return self._win_percent(self.days[0] - ONE_DAY)

    def _win_percent(self, day: date) -> int:
        """The win probability once `day`'s games are played and its locks made."""
        mine, my_games = self.mine.week_after(day)
        theirs, their_games = self.theirs.week_after(day)
        return winprob.simulate([mine], theirs, {**my_games, **their_games},
                                lambda d: self.settings.floor_on(d, self.last_day),
                                self.sims, winprob.SEED)[0].percent

    # ---------- For the page ----------

    def to_dict(self) -> dict:
        """Everything the page shows, as plain lists and dicts (JSON)."""
        return {
            "days": [{"date": d.isoformat(), "name": f"{d:%A}"} for d in self.days],
            "mine": self._team_dict(self.mine), "theirs": self._team_dict(self.theirs),
            "opening": self.opening, "nights": [_night_dict(n) for n in self.nights],
            "finished": self.finished, "result": self.result, "sims": self.sims,
        }

    def _team_dict(self, team: DemoTeam) -> dict:
        first = (self.days[len(self.nights)] if not self.finished else
                 self.days[-1] + ONE_DAY)
        left = team.games_left(first)

        def player(pid: str | None) -> dict | None:
            if pid is None:
                return None
            p = team.players[pid]
            return {"name": p.name, "team": p.team, "positions": sorted(p.positions),
                    "average": p.average, "swing": p.swing,
                    "played": pid in team.last_game,       # False: no score yet
                    "sat_out": pid in team.last_game and team.last_game[pid] is None,
                    "games": [{"day": f"{g.day:%a}", "opponent": g.opponent}
                              for g in left.get(pid, [])]}

        def status(s: Slot) -> str | None:
            if s.player_id is None:
                return None
            return FINAL if s.player_id in team.final else LOCK if s.locked else WAIT

        seated = {s.player_id for s in team.slots}
        return {"slots": [{"label": s.label, "player": player(s.player_id), "score": s.score,
                           "status": status(s)} for s in team.slots],
                # Benched to make room for a lock; back in a slot when he plays.
                "bench": [player(pid) for pid in team.players if pid not in seated],
                "total": team.total()}


def _night_dict(night: Night) -> dict:
    def call(c: Call) -> dict:
        return {"name": c.player.name, "team": c.player.team, "opponent": c.opponent,
                "score": c.score, "verdict": FINAL if c.final else c.verdict, "slot": c.slot,
                "reason": c.reason}
    return {"date": night.day.isoformat(), "name": f"{night.day:%A}",
            "mine": [call(c) for c in night.mine], "theirs": [call(c) for c in night.theirs],
            "percent": night.percent, "change": night.change}


# ---------- Dealing the teams ----------

def fill_slots(players: list[DemoPlayer]) -> list[Slot] | None:
    """These 9 players in the 9 starting slots, or None if they can't fill them all."""
    can = [[1.0 if can_fill(kind, set(p.positions)) else 0.0 for p in players]
           for kind in STARTING_SLOTS]
    picks = best_assignment(can)
    if not all(can[i][j] for i, j in enumerate(picks)):
        return None
    return [Slot(label, kind, players[j].id, 0.0)
            for label, kind, j in zip(slot_labels(STARTING_SLOTS), STARTING_SLOTS, picks)]


def deal_team(pool: list[DemoPlayer], games: dict[str, dict[str, str]],
              rng: random.Random) -> DemoTeam:
    """9 random players from the pool who can fill the 9 slots.

    `games`: each NBA team's week, {"BOS": {"2026-12-14": "vs NYK"}}.
    """
    while True:
        players = rng.sample(pool, len(STARTING_SLOTS))
        slots = fill_slots(players)
        if slots:
            break
    slate = {p.id: [FutureGame(p.id, date.fromisoformat(day),
                               GameForecast(p.average, p.swing, CHANCE_TO_PLAY), opponent)
                    for day, opponent in sorted(games[p.team].items())] for p in players}
    return DemoTeam(players, slots, slate)


def deal_week(data: dict, rng: random.Random, sims: int = SIMULATIONS) -> DemoWeek:
    """Two random teams with no player in common, however lopsided."""
    pool = [DemoPlayer(p["id"], p["name"], p["team"], frozenset(p["positions"]),
                       p["average"], p["swing"]) for p in data["players"]]
    mine = deal_team(pool, data["games"], rng)
    theirs = deal_team([p for p in pool if p.id not in mine.players], data["games"], rng)
    return DemoWeek([date.fromisoformat(d) for d in data["days"]], mine, theirs,
                    rng.randrange(2**31), sims)


def new_week(data: dict, seed: int, sims: int = SIMULATIONS) -> DemoWeek:
    """A fair random matchup from demo/players.json. The same seed gives the
    same week, on every computer."""
    rng = random.Random(seed)
    low, high = FAIR_ODDS
    for _ in range(MAX_DEALS):
        week = deal_week(data, rng, min(QUICK_SIMULATIONS, sims))
        if not low <= week.opening <= high:
            continue
        week.sims = sims
        week.opening = week._opening_percent()   # again, with all the simulated weeks
        if low <= week.opening <= high:
            return week
    week.sims = sims
    week.opening = week._opening_percent()
    return week
