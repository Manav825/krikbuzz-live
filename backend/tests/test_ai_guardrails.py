import asyncio
import ai_service
import cricket


def test_commentary_input_contains_only_ball_fields():
    ball = {
        "seq": 10,
        "match_id": "demo",
        "cycle": 1,
        "innings": 1,
        "over": 2,
        "ball_in_over": 3,
        "batter": "Virat Kohli",
        "bowler": "Mitchell Starc",
        "runs_batter": 4,
        "runs_extras": 0,
        "total_runs": 4,
        "extra_type": "none",
        "is_legal": True,
        "is_wicket": False,
        "wicket_type": None,
        "secret_score": "150/2",  # must NOT leak into commentary input
    }
    filtered = ai_service.build_ball_commentary_input(ball)
    assert "secret_score" not in filtered
    assert filtered["batter"] == "Virat Kohli"
    assert filtered["runs_batter"] == 4


def test_fallback_ask_answers_real_stats_and_refuses_unknowns():
    match = {
        "id": "demo",
        "team_a": "India",
        "team_b": "Australia",
        "overs_per_innings": 5,
        "status": "live",
        "current_cycle": 1,
    }
    balls = [
        {
            "seq": 1,
            "match_id": "demo",
            "cycle": 1,
            "innings": 1,
            "over_number": 1,
            "ball_in_over": 1,
            "is_legal": True,
            "runs_batter": 6,
            "runs_extras": 0,
            "extra_type": "none",
            "is_wicket": False,
            "wicket_type": None,
            "batter": "Rohit Sharma",
            "bowler": "Pat Cummins",
        }
    ]
    state = cricket.build_match_state(match, balls)

    ans_top = ai_service._fallback_grounded_answer("Who is the top scorer?", state)
    assert "Rohit Sharma" in ans_top and "6 runs" in ans_top

    ans_unknown = ai_service._fallback_grounded_answer("What is the weather in Mumbai?", state)
    assert "cannot answer" in ans_unknown.lower()


def test_moderation_parses_blocked_and_allowed_json(monkeypatch):
    async def fake_block(*args, **kwargs):
        return '{"allowed": false, "reason": "Harassment"}'

    monkeypatch.setattr(ai_service, "_call_gemini", fake_block)
    allowed, reason = asyncio.run(ai_service.moderate_chat_message("terrible abuse"))
    assert allowed is False
    assert "Harassment" in reason

    async def fake_allow(*args, **kwargs):
        return '```json\n{"allowed": true, "reason": "Normal cricket banter"}\n```'

    monkeypatch.setattr(ai_service, "_call_gemini", fake_allow)
    allowed, _ = asyncio.run(ai_service.moderate_chat_message("What a massive six!"))
    assert allowed is True