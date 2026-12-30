"""Chance to play, from a player's Sleeper injury status.

The chances are a table in settings.py, which each user can change in .env.
"Out" only covers the NEXT game, not the whole week, so each status has
one chance for the next game and another for games later in the week.
"""

from __future__ import annotations

from .settings import PLAY_CHANCE

# Other spellings of the statuses in the table.
_ALIASES = {"game time decision": "GTD", "day to day": "DTD", "q": "Questionable",
            "d": "Doubtful", "o": "Out", "p": "Probable", "suspended": "Sus"}


def _key(status: str | None) -> str | None:
    """The table's name for a status. One it doesn't have is treated like GTD."""
    if not status:
        return None
    s = status.strip().lower()
    for key in PLAY_CHANCE:
        if key and key.lower() == s:
            return key
    return _ALIASES.get(s, "GTD")


def play_chances(status: str | None, n_games: int,
                 table: dict[str | None, tuple[float, float]] = PLAY_CHANCE) -> list[float]:
    """Chance to play in each of his next `n_games` games. `table` is the
    user's own (Settings.play_chance); the default table otherwise."""
    next_game, later = table[_key(status)]
    return [next_game] + [later] * (n_games - 1) if n_games else []
