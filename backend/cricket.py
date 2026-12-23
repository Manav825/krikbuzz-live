from typing import Any

BUCKETS = ["0-5", "6-10", "11+"]
MAX_WICKETS = 10


def format_overs(legal_balls: int) -> str:
    """Convert legal ball count to cricket overs string (e.g., 7 -> '1.1')."""
    return f"{legal_balls // 6}.{legal_balls % 6}"


def compute_run_rate(runs: int, legal_balls: int) -> float:
    """Runs per over based strictly on legal deliveries."""
    if legal_balls <= 0:
        return 0.0
    return round((runs * 6) / legal_balls, 2)


def runs_to_bucket(runs: int) -> str:
    """Map total runs scored in an over to its prediction bucket."""
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def score_prediction(predicted_bucket: str, actual_runs: int) -> int:
    """10 pts for exact bucket, 3 pts for adjacent bucket, 0 otherwise."""
    if predicted_bucket not in BUCKETS:
        raise ValueError(f"Invalid bucket: {predicted_bucket}")

    actual_bucket = runs_to_bucket(actual_runs)
    distance = abs(BUCKETS.index(predicted_bucket) - BUCKETS.index(actual_bucket))

    if distance == 0:
        return 10
    if distance == 1:
        return 3
    return 0


def format_ball_record(row: Any) -> dict:
    """Normalize a DB row or dict into the public API / WebSocket ball shape."""
    data = dict(row)
    created_at = data.get("created_at")
    return {
        "type": "ball",
        "seq": int(data["seq"]),
        "match_id": data["match_id"],
        "cycle": int(data["cycle"]),
        "innings": int(data["innings"]),
        "over": int(data["over_number"]),
        "ball_in_over": int(data["ball_in_over"]),
        "is_legal": bool(data["is_legal"]),
        "runs_batter": int(data["runs_batter"]),
        "runs_extras": int(data["runs_extras"]),
        "total_runs": int(data["runs_batter"]) + int(data["runs_extras"]),
        "extra_type": data["extra_type"],
        "is_wicket": bool(data["is_wicket"]),
        "wicket_type": data.get("wicket_type"),
        "batter": data["batter"],
        "bowler": data["bowler"],
        "commentary": data.get("commentary"),
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
    }


def summarize_innings(
    balls: list[dict],
    batting_team: str,
    bowling_team: str,
    overs_per_innings: int,
    target: int | None = None,
) -> dict:
    """Compute exact scorecard, batting/bowling cards, and over totals for one innings."""
    runs = 0
    wickets = 0
    legal_balls = 0
    extras = {"wide": 0, "noball": 0, "bye": 0, "legbye": 0, "total": 0}

    batting: dict[str, dict] = {}
    bowling: dict[str, dict] = {}
    overs_map: dict[int, dict] = {}
    fall_of_wickets: list[dict] = []

    for b in balls:
        ball_runs_batter = int(b["runs_batter"])
        ball_runs_extras = int(b["runs_extras"])
        ball_total = ball_runs_batter + ball_runs_extras
        extra_type = b.get("extra_type", "none")
        is_legal = bool(b["is_legal"])
        is_wicket = bool(b["is_wicket"])
        over_num = int(b["over_number"])
        batter = b["batter"]
        bowler = b["bowler"]

        runs += ball_total
        if is_legal:
            legal_balls += 1

        if ball_runs_extras > 0:
            extras["total"] += ball_runs_extras
            if extra_type in extras:
                extras[extra_type] += ball_runs_extras

        # --- Batting stats ---
        if batter not in batting:
            batting[batter] = {
                "name": batter,
                "runs": 0,
                "balls": 0,
                "fours": 0,
                "sixes": 0,
                "out": False,
                "wicket_type": None,
            }
        b_stat = batting[batter]
        b_stat["runs"] += ball_runs_batter
        if extra_type != "wide":  # wides are not counted as balls faced
            b_stat["balls"] += 1
        if ball_runs_batter == 4:
            b_stat["fours"] += 1
        elif ball_runs_batter == 6:
            b_stat["sixes"] += 1

        # --- Bowling stats ---
        if bowler not in bowling:
            bowling[bowler] = {
                "name": bowler,
                "legal_balls": 0,
                "runs_conceded": 0,
                "wickets": 0,
            }
        bw_stat = bowling[bowler]
        if is_legal:
            bw_stat["legal_balls"] += 1
        # Byes and leg-byes do not count against a bowler's economy
        bowler_extras = ball_runs_extras if extra_type in ("wide", "noball") else 0
        bw_stat["runs_conceded"] += ball_runs_batter + bowler_extras

        # --- Over-by-over summary ---
        if over_num not in overs_map:
            overs_map[over_num] = {
                "over": over_num,
                "runs": 0,
                "wickets": 0,
                "legal_balls": 0,
                "is_complete": False,
            }
        ov = overs_map[over_num]
        ov["runs"] += ball_total
        if is_legal:
            ov["legal_balls"] += 1
        if ov["legal_balls"] >= 6:
            ov["is_complete"] = True

        # --- Wickets ---
        if is_wicket:
            wickets += 1
            ov["wickets"] += 1
            b_stat["out"] = True
            b_stat["wicket_type"] = b.get("wicket_type") or "out"
            if (b.get("wicket_type") or "").lower() != "run out":
                bw_stat["wickets"] += 1
            fall_of_wickets.append(
                {
                    "wicket": wickets,
                    "batter": batter,
                    "score": f"{runs}/{wickets}",
                    "over": format_overs(legal_balls),
                }
            )

    # Finalize strike rates & economy rates
    batting_card = []
    for stat in batting.values():
        sr = round((stat["runs"] / stat["balls"]) * 100, 2) if stat["balls"] > 0 else 0.0
        batting_card.append({**stat, "strike_rate": sr})

    bowling_card = []
    for stat in bowling.values():
        econ = compute_run_rate(stat["runs_conceded"], stat["legal_balls"])
        bowling_card.append(
            {
                **stat,
                "overs": format_overs(stat["legal_balls"]),
                "economy": econ,
            }
        )

    top_scorer = (
        max(batting_card, key=lambda x: (x["runs"], -x["balls"]))
        if batting_card
        else None
    )
    top_bowler = (
        max(bowling_card, key=lambda x: (x["wickets"], -x["runs_conceded"]))
        if bowling_card
        else None
    )

    max_balls = overs_per_innings * 6
    target_reached = target is not None and runs >= target
    is_complete = (legal_balls >= max_balls) or (wickets >= MAX_WICKETS) or target_reached

    return {
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        "runs": runs,
        "wickets": wickets,
        "legal_balls": legal_balls,
        "overs": format_overs(legal_balls),
        "run_rate": compute_run_rate(runs, legal_balls),
        "extras": extras,
        "is_complete": is_complete,
        "overs_summary": [overs_map[k] for k in sorted(overs_map.keys())],
        "batting_card": batting_card,
        "bowling_card": bowling_card,
        "fall_of_wickets": fall_of_wickets,
        "top_scorer": top_scorer,
        "top_bowler": top_bowler,
    }


def build_match_state(match: dict, cycle_balls: list[dict]) -> dict:
    """Build full deterministic match state for API, UI, predictions, and AI Q&A."""
    overs_per_innings = int(match["overs_per_innings"])
    team_a = match["team_a"]
    team_b = match["team_b"]

    inn1_balls = [b for b in cycle_balls if int(b["innings"]) == 1]
    inn2_balls = [b for b in cycle_balls if int(b["innings"]) == 2]

    inn1 = summarize_innings(inn1_balls, team_a, team_b, overs_per_innings)
    target = (inn1["runs"] + 1) if inn1["is_complete"] else None
    inn2 = summarize_innings(inn2_balls, team_b, team_a, overs_per_innings, target=target)

    if inn1["is_complete"]:
        current_innings = 2
        active = inn2
    else:
        current_innings = 1
        active = inn1

    # 1-indexed over currently being bowled (or next over if previous just finished)
    current_over = min((active["legal_balls"] // 6) + 1, overs_per_innings)

    # Determine match result once innings 2 finishes
    result = None
    if inn1["is_complete"] and inn2["is_complete"]:
        if inn2["runs"] >= target:
            wickets_left = MAX_WICKETS - inn2["wickets"]
            result = f"{team_b} won by {wickets_left} wickets"
        elif inn1["runs"] > inn2["runs"]:
            margin = inn1["runs"] - inn2["runs"]
            result = f"{team_a} won by {margin} runs"
        else:
            result = "Match tied"

    # Match-wide top performers across both innings (useful for "Ask the match")
    all_batters = inn1["batting_card"] + inn2["batting_card"]
    all_bowlers = inn1["bowling_card"] + inn2["bowling_card"]

    match_top_scorer = (
        max(all_batters, key=lambda x: (x["runs"], -x["balls"]))
        if all_batters
        else None
    )
    match_top_bowler = (
        max(all_bowlers, key=lambda x: (x["wickets"], -x["runs_conceded"]))
        if all_bowlers
        else None
    )

    last_seq = int(cycle_balls[-1]["seq"]) if cycle_balls else 0

    return {
        "match_id": match["id"],
        "team_a": team_a,
        "team_b": team_b,
        "overs_per_innings": overs_per_innings,
        "cycle": int(match["current_cycle"]),
        "status": "completed" if result else match["status"],
        "current_innings": current_innings,
        "current_over": current_over,
        "target": target,
        "result": result,
        "last_seq": last_seq,
        "total_balls_recorded": len(cycle_balls),
        "innings_1": inn1,
        "innings_2": inn2,
        "match_top_scorer": match_top_scorer,
        "match_top_bowler": match_top_bowler,
    }