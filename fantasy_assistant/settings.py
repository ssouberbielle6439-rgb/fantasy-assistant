"""The strategy numbers each user can change in .env, and their defaults.

These are preferences, not facts Sleeper can tell us: how good a score has to
be before you'd lock it, and how likely a player with each injury status is to
play. The defaults are Santiago's own values. They fit a league that scores
like his (a point is worth 0.5, a rebound 1), so a league with bigger scores
needs a higher target and floor.

Every setting is optional. Leave a line out of .env (or blank) and its default
is used. A value that can't be read never stops the app: the default is used
and a warning says so.

    LOCK_TARGET_POINTS=25        locks below this are labeled, not blocked
    LOCK_FLOOR_POINTS=23         locks below this are held back
    LAST_DAY_FLOOR_POINTS=20     the floor on the week's last day with games
    PLAY_CHANCE_GTD=65/85        % chance to play: next game / later this week
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from datetime import date
from typing import Mapping

# 25 is a TARGET: locks below it are fine, just labeled. The FLOOR is the real
# limit: below it, a lock is held back (unless nobody else can fill the slot).
# On the week's last day with NBA games few chances are left, so the floor drops.
# That's Sunday, except in All-Star week (Thursday 2/18 in 2027).
LOCK_TARGET = 25.0
LOCK_FLOOR = 23.0
LAST_DAY_FLOOR = 20.0

# Sleeper injury status: (chance to play the next game, later games this week).
# "Out" only covers the NEXT game, not the whole week, which is why each status
# has two chances. None = no injury status.
PLAY_CHANCE: dict[str | None, tuple[float, float]] = {
    None:            (0.97, 0.97),  # regular; not 100%, surprise rest nights happen
    "Probable":      (0.90, 0.97),
    "Questionable":  (0.65, 0.85),
    "GTD":           (0.65, 0.85),  # game-time decision: most likely 50-75%
    "DTD":           (0.45, 0.70),  # day-to-day: around 50% or below
    "Doubtful":      (0.15, 0.50),
    "Out":           (0.00, 0.45),  # out for the next game, then DTD-level
    "IR":            (0.00, 0.00),  # injured reserve: out for an extended period
    "Sus":           (0.00, 0.00),  # suspension length unknown; assume the week
}

# The .env name for each status: PLAY_CHANCE_REGULAR, PLAY_CHANCE_GTD, ...
_CHANCE_PREFIX = "PLAY_CHANCE_"
_CHANCE_NAMES = {_CHANCE_PREFIX + {None: "REGULAR", "Sus": "SUSPENDED"}.get(s, str(s).upper()): s
                 for s in PLAY_CHANCE}


@dataclass(frozen=True)
class Settings:
    """One user's strategy numbers. Settings() is the defaults."""
    lock_target: float = LOCK_TARGET
    lock_floor: float = LOCK_FLOOR
    last_day_floor: float = LAST_DAY_FLOOR
    play_chance: dict[str | None, tuple[float, float]] = field(
        default_factory=lambda: dict(PLAY_CHANCE))

    def floor_on(self, day: date, last_day: date | None = None) -> float:
        """Lowest score worth locking on this day. `last_day` is the week's
        last day with NBA games (schedule.last_game_day); without it, Sunday."""
        is_last = day >= last_day if last_day else day.weekday() == 6
        return self.last_day_floor if is_last else self.lock_floor


def _points(text: str) -> float | None:
    """'22.5' -> 22.5. None if it isn't a number, or is negative."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and value >= 0 else None  # no 'nan' or 'inf'


def _chances(text: str) -> tuple[float, float] | None:
    """'65/85' (or '65% / 85%') -> (0.65, 0.85). None if it isn't two percents."""
    parts = [_points(p.strip().rstrip("%")) for p in text.split("/")]
    if len(parts) != 2 or any(p is None or p > 100 for p in parts):
        return None
    return parts[0] / 100, parts[1] / 100


def from_env(env: Mapping[str, str] = os.environ) -> tuple[Settings, list[str]]:
    """(the settings in `env`, warnings), with the default for anything missing
    or unreadable. main() loads .env into os.environ before any command runs."""
    warnings = []

    def points(name: str, default: float) -> float:
        text = (env.get(name) or "").strip()
        value = _points(text) if text else default
        if value is None:
            warnings.append(f"{name}={text!r} isn't a number of points, so using {default:g}")
            return default
        return value

    target = points("LOCK_TARGET_POINTS", LOCK_TARGET)
    floor = points("LOCK_FLOOR_POINTS", LOCK_FLOOR)
    last_day = points("LAST_DAY_FLOOR_POINTS", LAST_DAY_FLOOR)
    # Allowed, but almost surely a mistake, so say it instead of guessing a fix.
    if not last_day <= floor <= target:
        warnings.append(f"your lock settings are out of order: last-day floor {last_day:g}, "
                        f"floor {floor:g}, target {target:g} (each is usually at least as high "
                        f"as the one before)")

    chances = dict(PLAY_CHANCE)
    for name in sorted(n for n in env if n.startswith(_CHANCE_PREFIX)):
        text = (env[name] or "").strip()
        if name not in _CHANCE_NAMES:
            warnings.append(f"{name} isn't a status this app knows, so it's ignored. "
                            f"The names are: {', '.join(_CHANCE_NAMES)}")
        elif text:
            status, value = _CHANCE_NAMES[name], _chances(text)
            if value is None:
                now, later = PLAY_CHANCE[status]
                warnings.append(f"{name}={text!r} isn't two percents like 65/85, so using "
                                f"{now * 100:.0f}/{later * 100:.0f}")
            else:
                chances[status] = value
    return Settings(target, floor, last_day, chances), warnings
