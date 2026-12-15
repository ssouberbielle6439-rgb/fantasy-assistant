"""Who won each finished week, as Santiago confirmed it.

Sleeper's API totals can be wrong even weeks after a week ends (week 4 said
236.0; the Sleeper app and our own total said 264.0), and our total misses any
lock made without rerunning advise (week 6: ours 239.7 to 212.3, the app
274.2 to 241.1). So `review` shows both as information, asks once per finished
week whether you won, then asks for the final score from the Sleeper app
(optional). The answers decide, for the matchup grades and the calibration
check (odds_review.py).

Saved as results.json in the state folder, next to the lock files, so it syncs
between computers with the notes repo:

    {"2026-11-23": {"result": "won", "mine": 239.7, "theirs": 212.3,
                    "theirs_source": "ours", "app_mine": 274.2, "app_theirs": 241.1,
                    "confirmed": "2026-12-15T19:05:00"}}

`mine`/`theirs` are the totals shown when you answered, kept for reference;
`app_mine`/`app_theirs` are the Sleeper app's final score (null if skipped),
which the matchup grade uses instead of ours.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import locks

FILE_NAME = "results.json"


def _path() -> Path:
    # Looked up when it runs, so state.use() (and the tests) can move the folder.
    return locks.STATE_DIR / FILE_NAME


def load(path: Path | None = None) -> dict[str, dict]:
    """week_start -> the saved answer (empty if none saved yet)."""
    path = path or _path()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def results(path: Path | None = None) -> dict[str, str]:
    """week_start -> "won", "lost" or "tied"."""
    return {week: saved["result"] for week, saved in load(path).items()}


def save(week_start: str, result: str, mine: float, theirs: float, theirs_source: str,
         app_score: tuple[float, float] | None = None, path: Path | None = None) -> None:
    """Save one week's answer, replacing any earlier one. `app_score` is the
    Sleeper app's final (yours, theirs), or None if you skipped it."""
    path = path or _path()
    saved = load(path)
    app_mine, app_theirs = app_score if app_score else (None, None)
    saved[week_start] = {"result": result, "mine": mine, "theirs": theirs,
                         "theirs_source": theirs_source,
                         "app_mine": app_mine, "app_theirs": app_theirs,
                         "confirmed": datetime.now().isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(saved.items())), indent=2), encoding="utf-8")


def merge(mine: dict[str, dict], theirs: dict[str, dict]) -> tuple[dict[str, dict], list[str]]:
    """Combine two computers' answers. A week answered differently on each side
    (who won, or the app's score) keeps `mine` (the target's) and is listed, to
    check in Sleeper's app."""
    def answer_of(saved: dict) -> tuple:
        return saved["result"], saved.get("app_mine"), saved.get("app_theirs")

    merged, conflicts = dict(theirs), []
    for week, answer in mine.items():
        if week in theirs and answer_of(theirs[week]) != answer_of(answer):
            conflicts.append(week)
        merged[week] = answer
    return dict(sorted(merged.items())), conflicts
