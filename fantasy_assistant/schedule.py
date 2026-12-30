"""The NBA season schedule: which teams play on which days.

Downloaded from NBA.com once a week and cached in data/, so it works again
next season with no manual updates.

Once the season starts the schedule barely changes (the NBA Cup knockout
games get their teams in early December), and a postponed game already shows
up in Sleeper's statuses (schedule.still_to_come), so a weekly refresh is
plenty. If NBA.com can't be reached (it times out over a VPN), the saved copy
is used whatever its age, and with no saved copy, Sleeper's schedule. Each
fallback prints a one-line note.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MAX_AGE = 7 * 24 * 60 * 60  # a week; it was a day until 12/15 (see the docstring)

# Without a status from Sleeper's schedule, a game today counts as started
# from 7pm (most tip-offs are 7pm or later; some are as late as 10:30pm).
FALLBACK_TIPOFF_HOUR = 19
LOCK_BEFORE_TIPOFF = "plays today, lock before tip-off"

# Sleeper sometimes uses short team codes; NBA.com uses these.
TEAM_ALIASES = {"NO": "NOP", "GS": "GSW", "SA": "SAS", "NY": "NYK",
                "PHO": "PHX", "UTAH": "UTA", "WSH": "WAS"}


@dataclass(frozen=True)
class Game:
    game_id: str
    day: date
    home: str
    away: str

    def opponent_of(self, team: str) -> str:
        return f"vs {self.away}" if team == self.home else f"@{self.home}"


def nba_team(code: str | None) -> str | None:
    return TEAM_ALIASES.get(code, code) if code else None


def _parse_day(row: dict) -> date | None:
    """NBA.com dates look like '2026-10-27T00:00:00Z' (Eastern date)."""
    raw = row.get("gameDateEst") or row.get("gameDate") or ""
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def parse_games(rows: list[dict]) -> list[Game]:
    """Raw schedule rows -> one Game per game id (rows can repeat per broadcaster)."""
    games: dict[str, Game] = {}
    for row in rows:
        day = _parse_day(row)
        gid = row.get("gameId")
        home, away = row.get("homeTeam_teamTricode"), row.get("awayTeam_teamTricode")
        if gid and day and home and away and gid not in games:
            games[gid] = Game(gid, day, home, away)
    return sorted(games.values(), key=lambda g: (g.day, g.game_id))


class ScheduleUnavailable(Exception):
    """Neither NBA.com nor Sleeper had the schedule, and nothing was saved."""


def _print_note(text: str) -> None:
    print(f"  ({text})")


def _download_nba_com(season: str) -> list[dict]:
    """The season's schedule rows from NBA.com, trimmed to what we use.
    Raises whatever nba_api raises (timeouts, refused connections, odd replies)."""
    from nba_api.stats.endpoints import scheduleleaguev2

    rows = scheduleleaguev2.ScheduleLeagueV2(season=season, timeout=60) \
        .get_normalized_dict()["SeasonGames"]
    if not rows:
        raise ValueError("NBA.com sent an empty schedule")
    return [{k: r.get(k) for k in ("gameId", "gameDateEst", "gameDate",
                                   "homeTeam_teamTricode", "awayTeam_teamTricode")}
            for r in rows]


def sleeper_games(season: str) -> list[Game]:
    """The season's games from Sleeper's schedule (regular season only), in
    NBA.com's team spelling. Raises sleeper_stats.SleeperStatsUnavailable if
    it isn't saved and can't be downloaded.

    Sleeper's game ids differ from NBA.com's, which is fine: the week grid
    only uses each game's day and teams.
    """
    from . import sleeper_stats

    teams = sleeper_stats.season_teams(season)
    games = [Game(game_id, date.fromisoformat(day), nba_team(home), nba_team(away))
             for game_id, (day, home, away) in teams.items()]
    return sorted(games, key=lambda g: (g.day, g.game_id))


def season_games(season: str, note=_print_note) -> list[Game]:
    """Every game of the season ("2026-27"), from NBA.com, cached a week.

    If NBA.com fails (it times out over a VPN and resets connections), this
    never stops the app: it uses the saved copy, however old, or else
    Sleeper's schedule, and calls `note` with one line saying so (printed by
    default). Only if both fail with nothing saved does it raise
    ScheduleUnavailable.
    """
    DATA_DIR.mkdir(exist_ok=True)
    cache = DATA_DIR / f"schedule_{season}.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < MAX_AGE:
        return parse_games(json.loads(cache.read_text(encoding="utf-8")))

    try:
        rows = _download_nba_com(season)
    except Exception as err:  # NBA.com errors come in many shapes (as in nba_stats.py)
        problem = f"NBA.com's schedule didn't download ({type(err).__name__})"
        if cache.exists():
            saved = datetime.fromtimestamp(cache.stat().st_mtime)
            note(f"{problem}; using the copy saved {saved:%m/%d}")
            return parse_games(json.loads(cache.read_text(encoding="utf-8")))
        from .sleeper_stats import SleeperStatsUnavailable

        try:
            games = sleeper_games(season)
        except SleeperStatsUnavailable as sleeper_err:
            raise ScheduleUnavailable(f"{problem}, Sleeper's didn't either ({sleeper_err}), "
                                      f"and no copy is saved. Try again later.") from err
        note(f"{problem}; using Sleeper's schedule")
        return games

    cache.write_text(json.dumps(rows), encoding="utf-8")
    return parse_games(rows)


def fantasy_week(today: date) -> list[date]:
    """Monday through Sunday of the week containing `today`."""
    monday = today - timedelta(days=today.weekday())
    return [monday + timedelta(days=i) for i in range(7)]


def last_game_day(games: list[Game], days: list[date]) -> date | None:
    """The last of `days` (a fantasy week) with any NBA game, or None if there
    are none. Usually Sunday; in All-Star week 2027 it's Thursday 2/18."""
    return max((g.day for g in games if g.day in days), default=None)


def team_games(games: list[Game], team: str, days: list[date]) -> dict[date, Game]:
    """A team's games on the given days, keyed by day."""
    wanted = set(days)
    return {g.day: g for g in games if g.day in wanted and team in (g.home, g.away)}


def still_to_come(day: date, now: datetime, status: str | None) -> bool:
    """Whether a game on `day` hasn't started yet at `now`.

    A game today is still to come while Sleeper's schedule says pre_game
    (it flips to in_game within a few minutes of tip-off). With no status
    (Sleeper's schedule couldn't be read, or doesn't list the game yet),
    the old rule applies: today's games count as started from 7pm.
    """
    if day != now.date():
        return day > now.date()
    if status is None:
        return now.hour < FALLBACK_TIPOFF_HOUR
    return status == "pre_game"


def playing_now(day: date, now: datetime, status: str | None) -> bool:
    """Whether a game on `day` is being played right now: it's today and
    Sleeper's schedule says in_game. (With no status we can't tell, so no.)

    In Sleeper a player can't be moved once his game starts, and if he's in a
    starting slot, that slot takes this game's score when it ends.
    """
    return day == now.date() and status == "in_game"


def games_to_come(slate: dict[date, Game], team: str, now: datetime,
                  today_statuses: dict[str, str] | None) -> dict[date, Game]:
    """The games in a team's slate that haven't started yet.

    `today_statuses` is {team: status} for today's games (from
    sleeper_stats.team_statuses), or None if it couldn't be read.
    """
    status = (today_statuses or {}).get(team)
    return {d: g for d, g in slate.items() if still_to_come(d, now, status)}


def games_that_count(slate: dict[date, Game], team: str, now: datetime,
                     today_statuses: dict[str, str] | None,
                     starting: bool) -> tuple[dict[date, Game], bool]:
    """The games that can still give a player's slot a score this week, and
    whether he's playing now.

    That's the games still to come, plus today's game if it's on right now
    and he's `starting` (in an open starting slot): his slot takes its score
    when it ends. A bench player's live game is lost to him, since a game
    that started while he sat on the bench doesn't count.
    """
    to_come = games_to_come(slate, team, now, today_statuses)
    today = now.date()
    live = (starting and today in slate
            and playing_now(today, now, (today_statuses or {}).get(team)))
    if live:
        to_come[today] = slate[today]
    return dict(sorted(to_come.items())), live


def tipoff_note(to_come: dict[date, Game], today: date) -> str:
    """The warning for a player whose next game is today and hasn't started:
    a score in hand must be locked before tip-off, or that game replaces it."""
    return LOCK_BEFORE_TIPOFF if today in to_come else ""
