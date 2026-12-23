import asyncio
import random
from collections import defaultdict
from typing import Awaitable, Callable

import cricket
import db
from ws_hub import hub

BALL_INTERVAL_SECONDS = 2.8

SQUADS = {
    "India": [
        "Rohit Sharma",
        "Shubman Gill",
        "Virat Kohli",
        "Suryakumar Yadav",
        "Rishabh Pant",
        "Hardik Pandya",
        "Ravindra Jadeja",
        "Axar Patel",
        "Kuldeep Yadav",
        "Jasprit Bumrah",
        "Arshdeep Singh",
    ],
    "Australia": [
        "Travis Head",
        "David Warner",
        "Mitchell Marsh",
        "Glenn Maxwell",
        "Marcus Stoinis",
        "Tim David",
        "Matthew Wade",
        "Pat Cummins",
        "Mitchell Starc",
        "Adam Zampa",
        "Josh Hazlewood",
    ],
}

WICKET_TYPES = ["caught", "bowled", "lbw", "caught behind", "run out"]

# Hooks filled in Step 5 (predictions) and Step 6 (AI commentary / innings summary)
on_ball_created: Callable[[dict], Awaitable[None]] | None = None
on_over_complete: Callable[[str, int, int, int, int], Awaitable[None]] | None = None
on_innings_complete: Callable[[str, int, int, dict], Awaitable[None]] | None = None

_match_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
_sim_task: asyncio.Task | None = None


def _pick_outcome() -> dict:
    """Weighted T20-style ball outcome generator."""
    outcomes = [
        # (runs_batter, runs_extras, extra_type, is_legal, is_wicket, weight)
        (0, 0, "none", True, False, 28),
        (1, 0, "none", True, False, 30),
        (2, 0, "none", True, False, 11),
        (3, 0, "none", True, False, 2),
        (4, 0, "none", True, False, 12),
        (6, 0, "none", True, False, 6),
        (0, 1, "wide", False, False, 4),
        (0, 1, "noball", False, False, 2),
        (0, 0, "none", True, True, 5),
    ]
    weights = [o[5] for o in outcomes]
    runs_batter, runs_extras, extra_type, is_legal, is_wicket, _ = random.choices(
        outcomes, weights=weights, k=1
    )[0]

    return {
        "runs_batter": runs_batter,
        "runs_extras": runs_extras,
        "extra_type": extra_type,
        "is_legal": is_legal,
        "is_wicket": is_wicket,
        "wicket_type": random.choice(WICKET_TYPES) if is_wicket else None,
    }


def _pick_players(innings_summary: dict, batting_team: str, bowling_team: str, over_number: int) -> tuple[str, str]:
    batters = SQUADS.get(batting_team, [f"{batting_team} Batter {i}" for i in range(1, 12)])
    bowlers = SQUADS.get(bowling_team, [f"{bowling_team} Bowler {i}" for i in range(1, 12)])[-5:]

    dismissed = {b["name"] for b in innings_summary["batting_card"] if b["out"]}
    active_batters = [name for name in batters if name not in dismissed][:2]
    batter = random.choice(active_batters) if active_batters else batters[-1]
    bowler = bowlers[(over_number - 1) % len(bowlers)]
    return batter, bowler


async def fetch_match_and_cycle_balls(match_id: str) -> tuple[dict | None, list[dict]]:
    pool = db.get_pool()
    match_row = await pool.fetchrow("SELECT * FROM matches WHERE id = $1", match_id)
    if match_row is None:
        return None, []

    match = dict(match_row)
    ball_rows = await pool.fetch(
        """
        SELECT * FROM balls
        WHERE match_id = $1 AND cycle = $2
        ORDER BY seq ASC
        """,
        match_id,
        match["current_cycle"],
    )
    return match, [dict(r) for r in ball_rows]


async def simulate_next_ball(match_id: str) -> dict | None:
    """Generate, store, and broadcast the next delivery for a match."""
    lock = _match_locks[match_id]
    async with lock:
        match, cycle_balls = await fetch_match_and_cycle_balls(match_id)
        if match is None:
            return None

        state = cricket.build_match_state(match, cycle_balls)
        pool = db.get_pool()

        # If both innings finished, advance to a fresh cycle while keeping seq increasing
        if state["status"] == "completed":
            new_cycle = int(match["current_cycle"]) + 1
            await pool.execute(
                "UPDATE matches SET current_cycle = $1, status = 'live' WHERE id = $2",
                new_cycle,
                match_id,
            )
            # Prune old cycles so 24/7 demo DB stays small (keep current + last 2 cycles)
            await pool.execute(
                "DELETE FROM balls WHERE match_id = $1 AND cycle < $2",
                match_id,
                new_cycle - 2,
            )
            await pool.execute(
                "DELETE FROM predictions WHERE match_id = $1 AND cycle < $2",
                match_id,
                new_cycle - 2,
            )

            match["current_cycle"] = new_cycle
            cycle_balls = []
            state = cricket.build_match_state(match, cycle_balls)

            await hub.broadcast(
                match_id,
                {"type": "cycle_reset", "match_id": match_id, "cycle": new_cycle},
            )

        innings_num = state["current_innings"]
        active_innings = state["innings_1"] if innings_num == 1 else state["innings_2"]
        legal_so_far = active_innings["legal_balls"]
        over_number = (legal_so_far // 6) + 1

        outcome = _pick_outcome()
        ball_in_over = (legal_so_far % 6) + 1 if outcome["is_legal"] else (legal_so_far % 6)
        batter, bowler = _pick_players(
            active_innings,
            active_innings["batting_team"],
            active_innings["bowling_team"],
            over_number,
        )

        row = await pool.fetchrow(
            """
            INSERT INTO balls (
                match_id, cycle, innings, over_number, ball_in_over, is_legal,
                runs_batter, runs_extras, extra_type, is_wicket, wicket_type,
                batter, bowler
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
            RETURNING *
            """,
            match_id,
            match["current_cycle"],
            innings_num,
            over_number,
            ball_in_over,
            outcome["is_legal"],
            outcome["runs_batter"],
            outcome["runs_extras"],
            outcome["extra_type"],
            outcome["is_wicket"],
            outcome["wicket_type"],
            batter,
            bowler,
        )

        raw_ball = dict(row)
        ball_payload = cricket.format_ball_record(raw_ball)

        # Broadcast immediately so live feed is NEVER blocked by AI or scoring
        await hub.broadcast(match_id, ball_payload)

        # Compute post-ball state to check if the over or innings just finished
        updated_balls = cycle_balls + [raw_ball]
        new_state = cricket.build_match_state(match, updated_balls)
        new_innings = new_state["innings_1"] if innings_num == 1 else new_state["innings_2"]

        over_finished = outcome["is_legal"] and (new_innings["legal_balls"] % 6 == 0)
        innings_finished = (not active_innings["is_complete"]) and new_innings["is_complete"]

        if (over_finished or innings_finished) and on_over_complete is not None:
            over_runs = sum(
                int(b["runs_batter"]) + int(b["runs_extras"])
                for b in updated_balls
                if int(b["innings"]) == innings_num and int(b["over_number"]) == over_number
            )
            await on_over_complete(
                match_id, int(match["current_cycle"]), innings_num, over_number, over_runs
            )

        if on_ball_created is not None:
            asyncio.create_task(on_ball_created(ball_payload))

        if innings_finished and on_innings_complete is not None:
            asyncio.create_task(
                on_innings_complete(match_id, int(match["current_cycle"]), innings_num, new_innings)
            )

        return ball_payload


async def _demo_loop() -> None:
    while True:
        try:
            await simulate_next_ball("demo")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[simulator] error on demo tick: {exc}")
        await asyncio.sleep(BALL_INTERVAL_SECONDS)


def start_demo_simulator() -> None:
    global _sim_task
    if _sim_task is None or _sim_task.done():
        _sim_task = asyncio.create_task(_demo_loop())


async def stop_demo_simulator() -> None:
    global _sim_task
    if _sim_task is not None and not _sim_task.done():
        _sim_task.cancel()
        try:
            await _sim_task
        except asyncio.CancelledError:
            pass
        _sim_task = None