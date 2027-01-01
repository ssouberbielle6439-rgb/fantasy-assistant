r"""Make demo/players.json: the players and the NBA week the demo uses.

    .venv\Scripts\python scripts\build_demo_players.py

Run it by hand when the averages should be fresher, then commit the file. The
demo page never calls Sleeper: it only reads this saved file.

What it does:
  1. Takes every player on a roster in the league (the league in .env), so the
     pool is players people really start. Nothing else about the league is
     used except its scoring rules.
  2. Works out each player's average and swing exactly like advise does
     (profile.build_profile), and keeps the ones averaging 18 or more.
  3. Adds one real week of the NBA schedule (DEMO_WEEK).

What's saved: names, NBA teams, positions, averages, swings and that week's
games. No usernames, league ids, team names or who has which player.

The first run downloads two seasons of game logs per player (a few minutes);
they're cached in data/ like advise's.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))   # so it runs as a plain script, without -m

from dotenv import load_dotenv

from fantasy_assistant import schedule, sleeper, sleeper_stats
from fantasy_assistant.profile import build_profile
from fantasy_assistant.service import CURRENT_SEASON, LAST_SEASON, player_name

OUTPUT = ROOT / "demo" / "players.json"
DEMO_WEEK = date(2026, 12, 14)   # a Monday; a normal week, 2 to 4 games per team
MIN_AVERAGE = 18.0               # good enough to start on most fantasy teams


def demo_data(profiles: list[tuple[str, dict, object]], games: list[schedule.Game],
              monday: date, made_on: date) -> dict:
    """The file's contents. `profiles`: (player id, Sleeper record, PlayerProfile)."""
    days = schedule.fantasy_week(monday)
    players = []
    for pid, record, prof in profiles:
        team = schedule.nba_team(record.get("team"))
        if team and prof.average >= MIN_AVERAGE and schedule.team_games(games, team, days):
            players.append({"id": pid, "name": player_name(record), "team": team,
                            "positions": sorted(record["fantasy_positions"]),
                            "average": prof.average, "swing": prof.swing})
    players.sort(key=lambda p: (-p["average"], p["name"]))
    week = {team: {day.isoformat(): game.opponent_of(team)
                   for day, game in sorted(schedule.team_games(games, team, days).items())}
            for team in sorted({p["team"] for p in players})}
    return {"made_on": made_on.isoformat(), "days": [d.isoformat() for d in days],
            "games": week, "players": players}


def main() -> None:
    load_dotenv(ROOT / ".env")
    league_id = os.environ["SLEEPER_LEAGUE_ID"]
    scoring = sleeper.get_league(league_id)["scoring_settings"]
    records = sleeper.get_players("nba")
    ids = sorted({pid for r in sleeper.get_rosters(league_id) for pid in (r.get("players") or [])})
    print(f"Reading game logs for {len(ids)} players...")

    profiles, skipped = [], []
    for pid in ids:
        record = records.get(pid, {})
        try:
            this = sleeper_stats.game_logs(pid, CURRENT_SEASON, True, max_age=6 * 3600)
            last = sleeper_stats.game_logs(pid, LAST_SEASON, False)
        except sleeper_stats.SleeperStatsUnavailable:
            skipped.append(player_name(record))
            continue
        time.sleep(0.1)                      # be polite to Sleeper
        prof = build_profile(player_name(record), this, last, scoring)
        if prof and record.get("fantasy_positions"):
            profiles.append((pid, record, prof))

    data = demo_data(profiles, schedule.season_games(CURRENT_SEASON), DEMO_WEEK, date.today())
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved {len(data['players'])} players averaging {MIN_AVERAGE:g}+ to "
          f"{OUTPUT.relative_to(ROOT)} ({OUTPUT.stat().st_size / 1024:.0f} KB)")
    if skipped:
        print(f"Skipped (Sleeper had no stats): {', '.join(skipped)}")


if __name__ == "__main__":
    main()
