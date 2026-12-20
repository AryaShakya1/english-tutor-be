"""Team ranking rules: pure functions. Equal scores share a rank (1, 1, 2, 3)."""
from app.domain.leaderboard import ScoreEntry, rank_scores


def order(ranked):
    return [(r.entry.name, r.rank) for r in ranked]


def test_higher_score_ranks_first():
    entries = [ScoreEntry("1", "low", 8, True), ScoreEntry("2", "high", 15, True), ScoreEntry("3", "mid", 10, True)]
    assert order(rank_scores(entries)) == [("high", 1), ("mid", 2), ("low", 3)]


def test_equal_scores_share_a_rank_and_the_next_rank_has_no_gap():  # TC-005
    entries = [
        ScoreEntry("1", "bea", 15, True), ScoreEntry("2", "amy", 15, True),
        ScoreEntry("3", "cal", 10, True), ScoreEntry("4", "dee", 0, True),
    ]
    assert order(rank_scores(entries)) == [("amy", 1), ("bea", 1), ("cal", 2), ("dee", 3)]


def test_a_tie_lists_more_days_played_first_then_the_name():  # TC-008
    entries = [
        ScoreEntry("1", "zed", 10, True, days_played=1),
        ScoreEntry("2", "amy", 10, True, days_played=1),
        ScoreEntry("3", "cal", 10, True, days_played=3),
    ]
    assert order(rank_scores(entries)) == [("cal", 1), ("amy", 1), ("zed", 1)]


def test_someone_with_nothing_finished_is_unranked_and_listed_last():
    entries = [ScoreEntry("1", "zed", 0, False), ScoreEntry("2", "amy", 0, False), ScoreEntry("3", "cal", 4, True)]
    assert order(rank_scores(entries)) == [("cal", 1), ("amy", None), ("zed", None)]


def test_finishing_a_lost_game_is_ranked_with_zero_points():
    assert order(rank_scores([ScoreEntry("1", "lost", 0, True), ScoreEntry("2", "none", 0, False)])) == [("lost", 1), ("none", None)]
