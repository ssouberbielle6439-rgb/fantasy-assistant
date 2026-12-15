"""Reviewing win probability: the odds calls (step B) and the saved odds (step A).

advise saves, in each run's `win_probability`, the odds of winning the matchup
and, for every score in hand, the odds call next to the points call
(`odds_calls`; `shown` marks a real disagreement, one advise printed). This
file grades them once the games are played. Like advice_log's grading it's
pure (no network): service.review fetches what it needs.

1. Each disagreement is graded twice:

   Points grade  The odds call gets the same next-game rule as every call
                 (advice_log.grade_lock / grade_pass): an odds LOCK is right if
                 his next game didn't beat the score, an odds PASS if it did.

   Matchup grade Once the week is over and Santiago has confirmed who won. What
                 the player gave you under each call: his score if locked, his
                 next game if passed (0 if he sat). Swap the call he didn't
                 follow into the final margin: "would have won it", "would have
                 lost it" or "no change". Grading on his next game, not on how
                 the slot finished, follows advice_log's rule (decided 11/12):
                 the slot's finish mixes in everything that happened after.

2. The summary: how often the calls disagreed, the matchup effect (weeks the
   odds call would have won minus weeks it would have lost), and the points the
   odds calls gave up, next to the expected points advise said they'd give up.

3. Calibration: the saved win probabilities grouped in ranges of 10 (one
   forecast per day: the day's last run), with how often Santiago actually won
   in each. If the odds are right, about 70% of the 70% forecasts win.

The final totals come from our own box scores (service.review), or from the
Sleeper app's final score when Santiago types it; who won is what Santiago
confirms (week_results.py), because Sleeper's API totals can be wrong even
weeks later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from .advice_log import (PENDING, RIGHT, SAME_SCORE, WRONG, Call, GameResult, SlotOutcome,
                         grade_lock, grade_pass, later_games)

# Who won a week
WON, LOST, TIED = "won", "lost", "tied"

# Matchup grades: what swapping in the call you didn't follow would have done
WOULD_WIN, WOULD_LOSE, WOULD_TIE = "would have won it", "would have lost it", "would have tied it"
NO_CHANGE = "no change"
UNKNOWN = "can't tell"

POINTS, ODDS = "points", "odds"   # which call you followed


def outcome(margin: float) -> str:
    """WON, LOST or TIED for a margin (your total minus theirs), to one decimal."""
    m = round(margin, 1)
    return WON if m > 0 else LOST if m < 0 else TIED


def win_value(result: str) -> float:
    """A win counts 1, a tie half (as in the win probability), a loss 0."""
    return {WON: 1.0, TIED: 0.5, LOST: 0.0}[result]


# ---------- The week's final totals ----------

@dataclass
class WeekFinal:
    """How a finished week ended: both totals, ours and Sleeper's API's, and,
    once you typed it, the final score from the Sleeper app.

    Yours is always ours (box scores and your saved locks). Theirs is ours when
    you saved their locks that week, else Sleeper's number, unconfirmed: without
    their locks we'd score every slot with its last game. Ours runs low when
    locks made late in the week weren't told to advise (week 6: ours 239.7 to
    212.3, the app 274.2 to 241.1), so the app's score, when given, decides
    the margin.
    """
    week_start: str
    week: int
    opponent: str
    mine: float                 # ours
    mine_sleeper: float         # Sleeper's API
    theirs_ours: float | None   # None when their locks weren't saved that week
    theirs_sleeper: float       # Sleeper's API
    result: str | None = None   # WON / LOST / TIED, once you confirmed it
    app_mine: float | None = None     # the Sleeper app's final score, if you typed it
    app_theirs: float | None = None

    @property
    def theirs(self) -> float:
        return self.theirs_ours if self.theirs_ours is not None else self.theirs_sleeper

    @property
    def theirs_is_sleepers(self) -> bool:
        return self.theirs_ours is None

    @property
    def has_app_score(self) -> bool:
        return self.app_mine is not None and self.app_theirs is not None

    @property
    def margin(self) -> float:
        """Your total minus theirs, the totals the matchup grade swaps a call
        into: the Sleeper app's final score if you typed it, else ours."""
        if self.has_app_score:
            return round(self.app_mine - self.app_theirs, 1)
        return round(self.mine - self.theirs, 1)

    @property
    def score_text(self) -> str:
        """'274.2 to 241.1 (Sleeper app)', or ours: '239.7 to 212.3'."""
        if self.has_app_score:
            return f"{self.app_mine:.1f} to {self.app_theirs:.1f} (Sleeper app)"
        return f"{self.mine:.1f} to {self.theirs:.1f}"

    @property
    def suggested(self) -> str | None:
        """The winner to offer as the default: when our totals and Sleeper's API
        agree on it. None when they disagree, so the question has no default."""
        ours = outcome(self.mine - self.theirs)
        sleepers = outcome(self.mine_sleeper - self.theirs_sleeper)
        return ours if ours == sleepers else None


# ---------- 1. Grading the disagreements ----------

@dataclass
class OddsDisagreement:
    """One odds call that disagreed with the points call (shown in advise)."""
    run_id: int
    week_start: str
    player_id: str
    player: str
    score: float
    points: str                 # LOCK, PASS or HELD: advise's call
    points_slot: str | None     # LOCK or HELD: the slot advise named
    odds: str                   # LOCK or PASS
    odds_slot: str | None       # LOCK: where the odds would lock him
    points_percent: int
    odds_percent: int
    expected_given_up: float    # expected points the odds call gives up (negative: gains)
    also_in: list[int] = field(default_factory=list)   # later runs that repeated it
    later: list[GameResult] = field(default_factory=list)
    verdict: str = PENDING      # the odds call's points grade
    detail: str = ""
    followed: str | None = None   # POINTS or ODDS, from your saved locks; None: neither
    matchup: str = PENDING        # a matchup grade, PENDING or UNKNOWN
    matchup_detail: str = ""
    # Both ways the week could have gone, once graded (WON / LOST / TIED)
    points_week: str | None = None
    odds_week: str | None = None

    def key(self) -> tuple:
        return (self.week_start, self.player_id, round(self.score, 1), self.odds, self.odds_slot)

    def result_of(self, call: str) -> float | None:
        """What he gave you under one of the two calls: his score if it locks,
        else his next game (0 if he sat; None if it isn't played yet). With no
        games left he keeps the score either way."""
        if self._kind(call) == "LOCK" or not self.later:
            return self.score
        return self.later[0].points

    def _kind(self, call: str) -> str:
        return self.points if call == POINTS else self.odds

    @property
    def given_up(self) -> float | None:
        """Points the odds call gave up against the points call (negative: gained),
        once his next game is played."""
        p, o = self.result_of(POINTS), self.result_of(ODDS)
        return None if p is None or o is None else round(p - o, 1)


def disagreements_in(entry: dict) -> list[OddsDisagreement]:
    """The odds calls advise showed in one saved run (none before step B)."""
    wp = entry.get("win_probability") or {}
    names = entry.get("names", {})
    return [OddsDisagreement(entry["id"], entry["week_start"], c["player_id"],
                             names.get(c["player_id"], "?"), c["score"], c["points"],
                             c.get("points_slot"), c["odds"], c.get("odds_slot"),
                             c["points_percent"], c["odds_percent"], c["points_given_up"])
            for c in wp.get("odds_calls") or [] if c.get("shown")]


def _which_followed(d: OddsDisagreement, outcomes: dict[str, SlotOutcome]) -> str | None:
    """Which call you followed: if this exact score ended up locked, the call
    that locked him (where both lock, the one naming that slot); otherwise the
    call that passed. None when neither matches.

    Only locks you told advise about are known, so a lock made later without
    rerunning advise looks like a pass."""
    locked_in = next((label for label, o in outcomes.items()
                      if o.locked and o.player_id == d.player_id
                      and abs(o.score - d.score) < SAME_SCORE), None)
    points_locks, odds_locks = d.points == "LOCK", d.odds == "LOCK"
    if locked_in is None:
        return ODDS if points_locks and not odds_locks else (
            POINTS if odds_locks and not points_locks else None)
    if points_locks and odds_locks:
        return ODDS if locked_in == d.odds_slot else POINTS if locked_in == d.points_slot else None
    return ODDS if odds_locks else POINTS


def odds_disagreements(entries: list[dict], outcomes_by_week: dict[str, dict[str, SlotOutcome]],
                       points_by_player: dict[str, dict[date, float]],
                       today: date) -> list[OddsDisagreement]:
    """Every distinct disagreement in these runs (oldest first), with its points
    grade and which call you followed. A disagreement repeated in later runs
    (same player, score and odds call) is graded once, under the first run."""
    first: dict[tuple, OddsDisagreement] = {}
    for entry in sorted(entries, key=lambda e: e["id"]):
        for d in disagreements_in(entry):
            if d.key() in first:
                first[d.key()].also_in.append(entry["id"])
                continue
            first[d.key()] = d
            d.later = later_games(entry, d.player_id, points_by_player.get(d.player_id, {}), today)
    for d in first.values():
        # The usual next-game grade, on the odds call. No outcomes: the slot's
        # finish and the override mark belong to the points call's line.
        as_call = Call(d.run_id, d.week_start, d.odds, d.odds_slot or "", d.odds_slot,
                       d.player_id, d.player, d.score, later=d.later)
        if d.odds == "LOCK":
            grade_lock(as_call)
        else:
            grade_pass(as_call, {}, {})
        d.verdict, d.detail = as_call.verdict, as_call.detail
        d.followed = _which_followed(d, outcomes_by_week.get(d.week_start, {}))
    return list(first.values())


def grade_matchup(d: OddsDisagreement, final: WeekFinal | None, week_over: bool) -> None:
    """Swap the call you didn't follow into the week's final margin."""
    d.points_week = d.odds_week = None
    if not week_over:
        d.matchup, d.matchup_detail = PENDING, "week not over"
        return
    if final is None:
        d.matchup, d.matchup_detail = UNKNOWN, "no final totals for this week"
        return
    if final.result is None:
        d.matchup, d.matchup_detail = PENDING, "confirm who won this week"
        return
    if outcome(final.margin) != final.result:
        # Only without the app's score: a typed score must agree with the answer.
        d.matchup, d.matchup_detail = UNKNOWN, (
            f"our totals ({final.score_text}) don't match the result you confirmed "
            f"({final.result}), and no final score from the Sleeper app was saved")
        return
    if d.followed is None:
        d.matchup, d.matchup_detail = UNKNOWN, "you followed neither call"
        return
    other = ODDS if d.followed == POINTS else POINTS
    actual, swapped = d.result_of(d.followed), d.result_of(other)
    if actual is None or swapped is None:   # can't happen once the week is over
        d.matchup, d.matchup_detail = UNKNOWN, "his next game isn't scored"
        return
    # + 0.0 turns -0.0 (float noise rounded, e.g. -18.6 - 2.1 + 20.7) into 0.0,
    # so a tie prints as "+0.0".
    new_margin = round(final.margin - actual + swapped, 1) + 0.0
    new_result = outcome(new_margin)
    d.matchup = NO_CHANGE if new_result == final.result else {
        WON: WOULD_WIN, LOST: WOULD_LOSE, TIED: WOULD_TIE}[new_result]
    d.matchup_detail = (f"the {other} call: {swapped:.1f} instead of {actual:.1f}, "
                        f"margin {final.margin:+.1f} -> {new_margin:+.1f}")
    if d.followed == POINTS:
        d.points_week, d.odds_week = final.result, new_result
    else:
        d.points_week, d.odds_week = new_result, final.result


# ---------- 2. The summary ----------

@dataclass
class OddsSummary:
    """'Odds vs points: disagreed 7 times; matchup effect +1 (won 1, lost 0);
    points given up 4.2 (expected 3.1)', plus the odds calls' points grades."""
    disagreed: int
    right: int                    # odds calls RIGHT on the next game
    graded: int                   # odds calls RIGHT or WRONG
    won: int                      # weeks the odds call would have won (or did) and points lost
    lost: int                     # the other way round
    effect: float                 # sum over graded matchups of odds' win value minus points'
    matchups_graded: int
    given_up: float | None        # actual points given up (negative: gained), None if none counted
    expected_given_up: float | None   # what advise expected for those same calls


def summarize(found: list[OddsDisagreement]) -> OddsSummary:
    graded = [d for d in found if d.verdict in (RIGHT, WRONG)]
    weeks = [d for d in found if d.points_week and d.odds_week]
    diffs = [win_value(d.odds_week) - win_value(d.points_week) for d in weeks]
    counted = [d for d in found if d.given_up is not None]
    return OddsSummary(
        disagreed=len(found),
        right=sum(d.verdict == RIGHT for d in graded), graded=len(graded),
        won=sum(x > 0 for x in diffs), lost=sum(x < 0 for x in diffs),
        effect=sum(diffs), matchups_graded=len(weeks),
        given_up=round(sum(d.given_up for d in counted), 1) if counted else None,
        expected_given_up=round(sum(d.expected_given_up for d in counted), 1) if counted else None)


# ---------- 3. Calibration ----------

@dataclass(frozen=True)
class Forecast:
    """One day's win probability (that day's last run) and how the week ended."""
    week_start: str
    day: date
    percent: int
    result: str


def daily_forecasts(entries: list[dict], results: dict[str, str]) -> list[Forecast]:
    """One forecast per day: the last run's win probability that day, for weeks
    whose result you confirmed (`results`: week_start -> WON/LOST/TIED). Several
    runs a few minutes apart would otherwise count the same forecast twice."""
    last: dict[tuple[str, date], dict] = {}
    for entry in sorted(entries, key=lambda e: e["time"]):
        wp = entry.get("win_probability")
        if wp and wp.get("percent") is not None and entry["week_start"] in results:
            last[(entry["week_start"], datetime.fromisoformat(entry["time"]).date())] = entry
    return [Forecast(week, day, e["win_probability"]["percent"], results[week])
            for (week, day), e in sorted(last.items())]


@dataclass(frozen=True)
class CalibrationRow:
    """'20-29%: won 1 of 3 (33%), 2 weeks; average forecast 24%'."""
    low: int            # 0, 10, ... 90 (90-100 includes 100)
    forecasts: int
    wins: float         # a tie counts half
    weeks: int
    average: float      # average forecast in the range, percent

    @property
    def high(self) -> int:
        return 100 if self.low == 90 else self.low + 9

    @property
    def won_percent(self) -> float:
        return 100 * self.wins / self.forecasts


def calibration(forecasts: list[Forecast]) -> list[CalibrationRow]:
    """The forecasts grouped in ranges of 10 percentage points (only ranges with any)."""
    groups: dict[int, list[Forecast]] = {}
    for f in forecasts:
        groups.setdefault(min(f.percent // 10 * 10, 90), []).append(f)
    return [CalibrationRow(low, len(fs), sum(win_value(f.result) for f in fs),
                           len({f.week_start for f in fs}), sum(f.percent for f in fs) / len(fs))
            for low, fs in sorted(groups.items())]
