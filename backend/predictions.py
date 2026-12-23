from typing import Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

import auth
import cricket
import db
import simulator
from ws_hub import hub

router = APIRouter(prefix="/api/matches", tags=["predictions"])


class PredictionRequest(BaseModel):
    innings: int = Field(ge=1, le=2)
    over: int = Field(ge=1)
    bucket: Literal["0-5", "6-10", "11+"]


def _format_prediction(row: asyncpg.Record) -> dict:
    return {
        "id": row["id"],
        "match_id": row["match_id"],
        "cycle": row["cycle"],
        "user_id": row["user_id"],
        "innings": row["innings"],
        "over": row["over_number"],
        "bucket": row["bucket"],
        "points": row["points"],
        "created_at": row["created_at"].isoformat(),
    }


async def get_leaderboard_data(match_id: str) -> list[dict]:
    pool = db.get_pool()
    rows = await pool.fetch(
        """
        SELECT
            u.id AS user_id,
            u.name,
            COALESCE(SUM(p.points), 0)::INT AS points,
            COUNT(p.id)::INT AS predictions,
            COUNT(*) FILTER (WHERE p.points = 10)::INT AS exact_hits
        FROM predictions p
        JOIN users u ON u.id = p.user_id
        WHERE p.match_id = $1
        GROUP BY u.id, u.name
        ORDER BY points DESC, exact_hits DESC, u.id ASC
        LIMIT 50
        """,
        match_id,
    )

    return [
        {
            "rank": idx + 1,
            "user_id": r["user_id"],
            "name": r["name"],
            "points": r["points"],
            "predictions": r["predictions"],
            "exact_hits": r["exact_hits"],
        }
        for idx, r in enumerate(rows)
    ]


async def score_over_predictions(
    match_id: str,
    cycle: int,
    innings: int,
    over_number: int,
    over_runs: int,
) -> None:
    """Called by simulator when an over finishes: scores predictions & broadcasts leaderboard."""
    pool = db.get_pool()
    actual_bucket = cricket.runs_to_bucket(over_runs)

    async with pool.acquire() as conn:
        async with conn.transaction():
            pending = await conn.fetch(
                """
                SELECT id, bucket
                FROM predictions
                WHERE match_id = $1
                  AND cycle = $2
                  AND innings = $3
                  AND over_number = $4
                  AND points IS NULL
                """,
                match_id,
                cycle,
                innings,
                over_number,
            )

            for row in pending:
                pts = cricket.score_prediction(row["bucket"], over_runs)
                await conn.execute(
                    "UPDATE predictions SET points = $1 WHERE id = $2",
                    pts,
                    row["id"],
                )

    leaderboard = await get_leaderboard_data(match_id)
    await hub.broadcast(
        match_id,
        {
            "type": "leaderboard",
            "match_id": match_id,
            "cycle": cycle,
            "innings": innings,
            "over": over_number,
            "actual_runs": over_runs,
            "actual_bucket": actual_bucket,
            "leaderboard": leaderboard,
        },
    )


@router.post("/{match_id}/predictions", status_code=status.HTTP_201_CREATED)
async def create_prediction(
    match_id: str,
    body: PredictionRequest,
    user: dict = Depends(auth.get_current_user),
):
    match, cycle_balls = await simulator.fetch_match_and_cycle_balls(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Match not found")

    overs_per_innings = int(match["overs_per_innings"])
    if body.over > overs_per_innings:
        raise HTTPException(
            status_code=400,
            detail=f"Over must be between 1 and {overs_per_innings}",
        )

    state = cricket.build_match_state(match, cycle_balls)
    if state["status"] == "completed":
        raise HTTPException(
            status_code=409,
            detail="Match cycle already finished; wait for the next cycle",
        )

    if body.innings < state["current_innings"]:
        raise HTTPException(
            status_code=409,
            detail="Predictions are locked for completed innings",
        )

    # Lock once the first ball of that over (or any later over in that innings) has been bowled
    over_started = any(
        int(b["innings"]) == body.innings and int(b["over_number"]) >= body.over
        for b in cycle_balls
    )
    if over_started:
        raise HTTPException(
            status_code=409,
            detail=f"Over {body.over} has already started; predictions are locked",
        )

    pool = db.get_pool()
    try:
        row = await pool.fetchrow(
            """
            INSERT INTO predictions (match_id, cycle, user_id, innings, over_number, bucket)
            VALUES ($1, $2, $3, $4, $5, $6)
            RETURNING *
            """,
            match_id,
            int(match["current_cycle"]),
            user["id"],
            body.innings,
            body.over,
            body.bucket,
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(
            status_code=409,
            detail="You already submitted a prediction for this over",
        )

    return {"prediction": _format_prediction(row)}


@router.get("/{match_id}/predictions/me")
async def get_my_predictions(
    match_id: str,
    user: dict = Depends(auth.get_current_user),
):
    pool = db.get_pool()
    match_row = await pool.fetchrow(
        "SELECT current_cycle FROM matches WHERE id = $1", match_id
    )
    if match_row is None:
        raise HTTPException(status_code=404, detail="Match not found")

    rows = await pool.fetch(
        """
        SELECT * FROM predictions
        WHERE match_id = $1 AND cycle = $2 AND user_id = $3
        ORDER BY innings ASC, over_number ASC
        """,
        match_id,
        match_row["current_cycle"],
        user["id"],
    )
    return {"predictions": [_format_prediction(r) for r in rows]}


@router.get("/{match_id}/leaderboard")
async def get_leaderboard(match_id: str):
    pool = db.get_pool()
    exists = await pool.fetchval("SELECT 1 FROM matches WHERE id = $1", match_id)
    if not exists:
        raise HTTPException(status_code=404, detail="Match not found")

    leaderboard = await get_leaderboard_data(match_id)
    return {"leaderboard": leaderboard}