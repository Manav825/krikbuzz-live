import pytest
import cricket


def make_ball(
    seq: int,
    innings: int = 1,
    over_number: int = 1,
    ball_in_over: int = 1,
    is_legal: bool = True,
    runs_batter: int = 0,
    runs_extras: int = 0,
    extra_type: str = "none",
    is_wicket: bool = False,
    wicket_type: str | None = None,
    batter: str = "Virat Kohli",
    bowler: str = "Pat Cummins",
) -> dict:
    return {
        "seq": seq,
        "match_id": "demo",
        "cycle": 1,
        "innings": innings,
        "over_number": over_number,
        "ball_in_over": ball_in_over,
        "is_legal": is_legal,
        "runs_batter": runs_batter,
        "runs_extras": runs_extras,
        "extra_type": extra_type,
        "is_wicket": is_wicket,
        "wicket_type": wicket_type,
        "batter": batter,
        "bowler": bowler,
    }


def test_format_overs_and_run_rate():
    assert cricket.format_overs(0) == "0.0"
    assert cricket.format_overs(1) == "0.1"
    assert cricket.format_overs(6) == "1.0"
    assert cricket.format_overs(7) == "1.1"
    assert cricket.compute_run_rate(5, 0) == 0.0  # wide on ball 0 must not divide by zero
    assert cricket.compute_run_rate(12, 6) == 12.0
    assert cricket.compute_run_rate(9, 3) == 18.0


def test_wides_and_noballs_do_not_increment_overs():
    balls = [
        make_ball(1, ball_in_over=0, is_legal=False, runs_extras=1, extra_type="wide"),
        make_ball(2, ball_in_over=0, is_legal=False, runs_batter=4, runs_extras=1, extra_type="noball"),
        make_ball(3, ball_in_over=1, is_legal=True, runs_batter=6),
    ]
    summary = cricket.summarize_innings(balls, "India", "Australia", overs_per_innings=5)

    assert summary["runs"] == 12
    assert summary["legal_balls"] == 1
    assert summary["overs"] == "0.1"
    assert summary["run_rate"] == 72.0
    # Batter faced the no-ball and legal ball, NOT the wide
    kohli = summary["batting_card"][0]
    assert kohli["runs"] == 10
    assert kohli["balls"] == 2
    assert kohli["fours"] == 1
    assert kohli["sixes"] == 1


def test_wicket_and_run_out_credit():
    balls = [
        make_ball(1, ball_in_over=1, is_wicket=True, wicket_type="bowled", batter="Rohit Sharma"),
        make_ball(2, ball_in_over=2, is_wicket=True, wicket_type="run out", batter="Shubman Gill"),
    ]
    summary = cricket.summarize_innings(balls, "India", "Australia", overs_per_innings=5)

    assert summary["wickets"] == 2
    assert len(summary["fall_of_wickets"]) == 2
    # Bowler gets credit for bowled, NOT for run out
    assert summary["bowling_card"][0]["wickets"] == 1


def test_prediction_buckets_and_scoring():
    assert cricket.runs_to_bucket(0) == "0-5"
    assert cricket.runs_to_bucket(5) == "0-5"
    assert cricket.runs_to_bucket(6) == "6-10"
    assert cricket.runs_to_bucket(10) == "6-10"
    assert cricket.runs_to_bucket(11) == "11+"

    # Exact match -> 10 pts
    assert cricket.score_prediction("0-5", 4) == 10
    assert cricket.score_prediction("6-10", 8) == 10
    assert cricket.score_prediction("11+", 15) == 10

    # Adjacent bucket -> 3 pts
    assert cricket.score_prediction("0-5", 7) == 3
    assert cricket.score_prediction("6-10", 3) == 3
    assert cricket.score_prediction("6-10", 14) == 3
    assert cricket.score_prediction("11+", 9) == 3

    # Opposite bucket -> 0 pts
    assert cricket.score_prediction("0-5", 12) == 0
    assert cricket.score_prediction("11+", 2) == 0

    with pytest.raises(ValueError):
        cricket.score_prediction("99+", 5)


def test_chase_completes_innings_two():
    match = {"id": "demo", "team_a": "India", "team_b": "Australia", "overs_per_innings": 1, "status": "live", "current_cycle": 1}
    balls = [
        # Innings 1: 1 full over, 8 runs
        *[make_ball(i, innings=1, over_number=1, ball_in_over=i, runs_batter=(2 if i <= 4 else 0)) for i in range(1, 7)],
        # Innings 2: chases 9 in just 2 balls (6 + 4 = 10)
        make_ball(7, innings=2, over_number=1, ball_in_over=1, runs_batter=6, batter="Travis Head", bowler="Jasprit Bumrah"),
        make_ball(8, innings=2, over_number=1, ball_in_over=2, runs_batter=4, batter="Travis Head", bowler="Jasprit Bumrah"),
    ]
    state = cricket.build_match_state(match, balls)

    assert state["target"] == 9
    assert state["innings_2"]["is_complete"] is True
    assert state["status"] == "completed"
    assert state["result"] == "Australia won by 10 wickets"
    assert state["match_top_scorer"]["name"] == "Travis Head"