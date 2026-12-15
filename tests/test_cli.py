"""The command-line layer (__main__.py): things that go wrong in printing."""

import io
import sys

from fantasy_assistant import advice_log
from fantasy_assistant.__main__ import main


def test_nurkic_in_piped_output_prints_a_question_mark_instead_of_crashing(monkeypatch):
    # 12/15: `review` crashed with UnicodeEncodeError on "J. Nurkić" when its
    # output went to a pipe, where Windows writes with cp1252 (no "ć"). `note`
    # prints the same saved names and needs no Sleeper login, so it stands in.
    advice_log.append({
        "time": "2026-11-26T09:57:57", "week": 6, "week_start": "2026-11-23",
        "first_day": "2026-11-26", "floor": 23.0, "target": 25.0,
        "slots": [{"slot": "UTIL2", "player_id": "1583", "score": 14.3, "status": "PASS"}],
        "locks": [], "held": [], "games_left": {}, "names": {"1583": "J. Nurkić"}})
    piped = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")  # like a pipe on Windows
    monkeypatch.setattr(sys, "stdout", piped)
    monkeypatch.setattr("fantasy_assistant.__main__.load_dotenv", lambda: None)  # not the real .env
    monkeypatch.setattr(sys, "argv", ["fantasy_assistant", "note"])

    assert main() == 0
    piped.flush()
    assert "PASS J. Nurki? 14.3 (UTIL2)" in piped.buffer.getvalue().decode("cp1252")
