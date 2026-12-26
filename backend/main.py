from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import ai_service
import auth
import chat
import cricket
import db
import predictions
import simulator
from ws_hub import hub


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_db()
    await auth.seed_admin()

    # Wire event hooks
    simulator.on_over_complete = predictions.score_over_predictions
    simulator.on_ball_created = ai_service.handle_ball_commentary
    simulator.on_innings_complete = ai_service.handle_innings_summary
    chat.moderate_fn = ai_service.moderate_chat_message

    simulator.start_demo_simulator()
    yield
    await simulator.stop_demo_simulator()
    await ai_service.close_ai_client()
    await db.close_db()


app = FastAPI(title="Krikbuzz Live API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(predictions.router)
app.include_router(chat.router)
app.include_router(ai_service.router)


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.get("/api/matches")
async def list_matches():
    pool = db.get_pool()
    rows = await pool.fetch("SELECT * FROM matches ORDER BY created_at ASC")
    matches = []
    for row in rows:
        match = dict(row)
        _, cycle_balls = await simulator.fetch_match_and_cycle_balls(match["id"])
        state = cricket.build_match_state(match, cycle_balls)
        matches.append(
            {
                "id": match["id"],
                "team_a": match["team_a"],
                "team_b": match["team_b"],
                "status": state["status"],
                "overs_per_innings": match["overs_per_innings"],
                "current_cycle": match["current_cycle"],
                "current_innings": state["current_innings"],
                "current_over": state["current_over"],
                "last_seq": state["last_seq"],
                "result": state["result"],
                "innings_1": {
                    "batting_team": state["innings_1"]["batting_team"],
                    "runs": state["innings_1"]["runs"],
                    "wickets": state["innings_1"]["wickets"],
                    "overs": state["innings_1"]["overs"],
                    "run_rate": state["innings_1"]["run_rate"],
                },
                "innings_2": {
                    "batting_team": state["innings_2"]["batting_team"],
                    "runs": state["innings_2"]["runs"],
                    "wickets": state["innings_2"]["wickets"],
                    "overs": state["innings_2"]["overs"],
                    "run_rate": state["innings_2"]["run_rate"],
                },
            }
        )
    return {"matches": matches}


@app.get("/api/matches/{match_id}")
async def get_match(match_id: str):
    ai_service.touch_activity(match_id)
    match, cycle_balls = await simulator.fetch_match_and_cycle_balls(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Match not found")
    state = cricket.build_match_state(match, cycle_balls)
    return {"match": state}


async def _fetch_balls_since(match_id: str, since: int) -> list[dict]:
    pool = db.get_pool()
    rows = await pool.fetch(
        """
        SELECT * FROM balls
        WHERE match_id = $1 AND seq > $2
        ORDER BY seq ASC
        """,
        match_id,
        since,
    )
    return [cricket.format_ball_record(r) for r in rows]


@app.get("/api/matches/{match_id}/balls")
async def get_balls(match_id: str, since: int = Query(default=0, ge=0)):
    ai_service.touch_activity(match_id)
    pool = db.get_pool()
    exists = await pool.fetchval("SELECT 1 FROM matches WHERE id = $1", match_id)
    if not exists:
        raise HTTPException(status_code=404, detail="Match not found")

    balls = await _fetch_balls_since(match_id, since)
    return {"balls": balls}


@app.post("/api/matches/{match_id}/simulate")
async def simulate_ball(match_id: str, _admin: dict = Depends(auth.require_admin)):
    ai_service.touch_activity(match_id)
    ball = await simulator.simulate_next_ball(match_id)
    if ball is None:
        raise HTTPException(status_code=404, detail="Match not found")
    return {"ball": ball}


@app.websocket("/ws")
async def match_websocket(
    ws: WebSocket,
    matchId: str = Query(...),
    since: int | None = Query(default=None, ge=0),
):
    pool = db.get_pool()
    exists = await pool.fetchval("SELECT 1 FROM matches WHERE id = $1", matchId)
    if not exists:
        await ws.close(code=4404, reason="Match not found")
        return

    client = await hub.connect(ws, matchId, since, _fetch_balls_since)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(matchId, client)
    except Exception:
        hub.disconnect(matchId, client)


FRONTEND_DIST = (Path(__file__).resolve().parent.parent / "frontend" / "dist").resolve()

if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")

        if full_path:
            candidate = (FRONTEND_DIST / full_path).resolve()
            if candidate.is_relative_to(FRONTEND_DIST) and candidate.is_file():
                headers = {"Cache-Control": "no-cache"} if candidate.name == "sw.js" else None
                return FileResponse(candidate, headers=headers)

        return FileResponse(FRONTEND_DIST / "index.html")