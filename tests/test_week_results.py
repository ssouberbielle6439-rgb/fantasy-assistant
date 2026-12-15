"""week_results.py: who won each finished week, as Santiago confirmed it
(results.json in the state folder), and merging it between computers."""

import json

from fantasy_assistant import locks, state, week_results

WEEK6, WEEK7 = "2026-11-23", "2026-11-30"


def test_results_json_lives_in_the_state_folder():
    # conftest points STATE_DIR at the test's temp folder, never notes/state/.
    week_results.save(WEEK6, "won", 239.7, 212.3, "ours", (274.2, 241.1))
    assert (locks.STATE_DIR / "results.json").exists()


def test_save_keeps_our_totals_and_the_sleeper_apps_score():
    week_results.save(WEEK6, "won", 239.7, 212.3, "ours", (274.2, 241.1))
    saved = week_results.load()[WEEK6]
    assert {k: v for k, v in saved.items() if k != "confirmed"} == {
        "result": "won", "mine": 239.7, "theirs": 212.3, "theirs_source": "ours",
        "app_mine": 274.2, "app_theirs": 241.1}
    assert week_results.results() == {WEEK6: "won"}


def test_a_skipped_app_score_is_saved_as_null():
    week_results.save(WEEK7, "lost", 201.0, 230.5, "sleeper")
    saved = week_results.load()[WEEK7]
    assert (saved["app_mine"], saved["app_theirs"], saved["theirs_source"]) == (
        None, None, "sleeper")


def test_saving_a_week_again_replaces_its_answer_and_keeps_the_others():
    week_results.save(WEEK7, "won", 220.0, 210.0, "ours")
    week_results.save(WEEK6, "lost", 239.7, 212.3, "ours")
    week_results.save(WEEK6, "won", 239.7, 212.3, "ours", (274.2, 241.1))
    assert week_results.results() == {WEEK6: "won", WEEK7: "won"}
    assert list(week_results.load()) == [WEEK6, WEEK7]   # sorted by week


def test_no_file_means_no_answers_yet():
    assert week_results.load() == {} and week_results.results() == {}


def answer(result, app=(None, None)):
    return {"result": result, "mine": 239.7, "theirs": 212.3, "theirs_source": "ours",
            "app_mine": app[0], "app_theirs": app[1], "confirmed": "2026-12-15T19:00:00"}


def test_merge_combines_weeks_and_flags_different_answers_keeping_this_computers():
    mine = {WEEK6: answer("won", (274.2, 241.1))}
    theirs = {WEEK6: answer("lost"), WEEK7: answer("won")}
    merged, conflicts = week_results.merge(mine, theirs)
    assert merged == {WEEK6: answer("won", (274.2, 241.1)), WEEK7: answer("won")}
    assert conflicts == [WEEK6]


def test_merge_flags_the_same_winner_with_a_different_app_score():
    _, conflicts = week_results.merge({WEEK6: answer("won", (274.2, 241.1))},
                                      {WEEK6: answer("won", (274.2, 214.1))})
    assert conflicts == [WEEK6]


def test_merge_of_the_same_answer_is_no_conflict():
    merged, conflicts = week_results.merge({WEEK6: answer("won")}, {WEEK6: answer("won")})
    assert (merged, conflicts) == ({WEEK6: answer("won")}, [])


def test_merge_folder_merges_results_week_by_week_and_leaves_the_original_alone(tmp_path):
    home, synced = tmp_path / "data", tmp_path / "notes" / "state"
    home.mkdir()
    synced.mkdir(parents=True)
    (home / "results.json").write_text(
        json.dumps({WEEK6: answer("lost"), WEEK7: answer("won")}), encoding="utf-8")
    (synced / "results.json").write_text(
        json.dumps({WEEK6: answer("won", (274.2, 241.1))}), encoding="utf-8")
    home_before = (home / "results.json").read_text(encoding="utf-8")

    report = state.merge_folder(home, synced)

    assert report == ["results.json: 2 confirmed week(s)",
                      f"  week of {WEEK6}: answered differently on each computer; kept this "
                      "one's. Check it in Sleeper's app."]
    assert week_results.load(synced / "results.json") == {
        WEEK6: answer("won", (274.2, 241.1)), WEEK7: answer("won")}
    assert (home / "results.json").read_text(encoding="utf-8") == home_before


def test_merge_folder_without_results_json_adds_nothing(tmp_path):
    home, synced = tmp_path / "data", tmp_path / "notes" / "state"
    home.mkdir()
    synced.mkdir(parents=True)
    assert state.merge_folder(home, synced) == []
    assert not (synced / "results.json").exists()
