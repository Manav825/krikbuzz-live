import asyncio
import json
import os
import re

from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

import cricket
import db
import simulator
from ws_hub import hub

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

router = APIRouter(prefix="/api/matches", tags=["ai"])

_client: genai.Client | None = None
# In-memory cache of latest innings highlights: {match_id: [summary_payload, ...]}
_innings_summaries: dict[str, list[dict]] = {}


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=400)


def _get_client() -> genai.Client | None:
    global _client
    if not GEMINI_API_KEY or GEMINI_API_KEY == "your-gemini-api-key-here":
        return None
    if _client is None:
        _client = genai.Client(api_key=GEMINI_API_KEY)
    return _client


async def close_ai_client() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aio.aclose()
        except Exception:
            pass
        _client = None


def _parse_json_text(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


async def _call_gemini(
    system_instruction: str,
    prompt: str,
    *,
    temperature: float = 0.0,
    max_output_tokens: int = 200,
    json_mode: bool = False,
    timeout_seconds: float = 8.0,
) -> str | None:
    client = _get_client()
    if client is None:
        return None

    config_kwargs: dict = {
        "system_instruction": system_instruction,
        "temperature": temperature,
        "max_output_tokens": max_output_tokens,
    }
    if json_mode:
        config_kwargs["response_mime_type"] = "application/json"

    try:
        response = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(**config_kwargs),
            ),
            timeout=timeout_seconds,
        )
        text = (response.text or "").strip()
        return text or None
    except Exception as exc:
        print(f"[ai_service] Gemini call failed: {exc}")
        return None


# --- M6(a): One-line ball commentary (ball data ONLY, non-blocking) ---

def build_ball_commentary_input(ball: dict) -> dict:
    """Restrict commentary context strictly to this single delivery's data."""
    return {
        "innings": ball["innings"],
        "over": ball["over"],
        "ball_in_over": ball["ball_in_over"],
        "batter": ball["batter"],
        "bowler": ball["bowler"],
        "runs_batter": ball["runs_batter"],
        "runs_extras": ball["runs_extras"],
        "total_runs": ball["total_runs"],
        "extra_type": ball["extra_type"],
        "is_legal": ball["is_legal"],
        "is_wicket": ball["is_wicket"],
        "wicket_type": ball["wicket_type"],
    }


def _fallback_ball_commentary(ball: dict) -> str:
    batter = ball["batter"]
    bowler = ball["bowler"]
    if ball["is_wicket"]:
        wtype = ball["wicket_type"] or "out"
        return f"WICKET! {bowler} dismisses {batter} ({wtype})."
    if ball["extra_type"] == "wide":
        return f"Wide called against {bowler}, {ball['total_runs']} extra added."
    if ball["extra_type"] == "noball":
        return f"No-ball from {bowler}! {ball['total_runs']} run(s) off the delivery."
    runs = ball["runs_batter"]
    if runs == 6:
        return f"SIX! {batter} launches {bowler} straight over the rope!"
    if runs == 4:
        return f"FOUR! {batter} threads it past the field off {bowler}."
    if runs == 0:
        return f"Dot ball — {bowler} keeps {batter} quiet."
    return f"{batter} picks up {runs} run(s) off {bowler}."


async def generate_ball_commentary(ball: dict) -> str:
    ball_only = build_ball_commentary_input(ball)
    system = (
        "You are a live cricket commentator. Write exactly ONE short, vivid sentence "
        "(max 22 words) describing this single ball. Use ONLY the facts in the JSON. "
        "Do NOT mention match totals, scores, targets, or anything not in the JSON."
    )
    text = await _call_gemini(
        system,
        json.dumps(ball_only),
        temperature=0.6,
        max_output_tokens=60,
        timeout_seconds=6.0,
    )
    if not text:
        return _fallback_ball_commentary(ball)
    # Keep strictly single-line
    return " ".join(text.splitlines()).strip()


async def handle_ball_commentary(ball: dict) -> None:
    """Background hook invoked after a ball is already broadcast."""
    try:
        line = await generate_ball_commentary(ball)
        pool = db.get_pool()
        await pool.execute(
            "UPDATE balls SET commentary = $1 WHERE seq = $2",
            line,
            ball["seq"],
        )
        await hub.broadcast(
            ball["match_id"],
            {
                "type": "commentary",
                "match_id": ball["match_id"],
                "seq": ball["seq"],
                "commentary": line,
            },
        )
    except Exception as exc:
        print(f"[ai_service] commentary background error on seq {ball.get('seq')}: {exc}")


# --- M5: AI Chat Moderation (blocks abuse with HTTP 422) ---

async def moderate_chat_message(text: str) -> tuple[bool, str]:
    system = (
        "You are a cricket match chat moderator. Return JSON ONLY with keys "
        '{"allowed": boolean, "reason": string}. '
        "ALLOW normal sports banter, excitement, and rivalry (e.g., 'What a killer shot!', "
        "'Australia is getting crushed!', 'Bowled him!'). "
        "BLOCK profanity, slurs, hate speech, personal insults/harassment, threats, or explicit abuse."
    )
    raw = await _call_gemini(
        system,
        f"Chat message: {json.dumps(text)}",
        temperature=0.0,
        max_output_tokens=80,
        json_mode=True,
        timeout_seconds=4.0,
    )
    if not raw:
        # Local regex check in chat.py already ran; fail open only on API timeout
        return True, "ok"

    try:
        parsed = _parse_json_text(raw)
        allowed = bool(parsed.get("allowed", True))
        reason = str(parsed.get("reason", "Policy violation")).strip() or "Policy violation"
        return allowed, reason
    except Exception:
        return True, "ok"


# --- M6(b): Grounded "Ask the match" (never invents numbers, refuses missing data) ---

def build_ask_snapshot(state: dict, cycle_balls: list[dict]) -> dict:
    """Compact, 100% deterministic JSON snapshot derived strictly from stored DB rows."""
    recent_balls = [
        {
            "seq": int(b["seq"]),
            "innings": int(b["innings"]),
            "over": int(b["over_number"]),
            "ball_in_over": int(b["ball_in_over"]),
            "batter": b["batter"],
            "bowler": b["bowler"],
            "runs_batter": int(b["runs_batter"]),
            "runs_extras": int(b["runs_extras"]),
            "extra_type": b["extra_type"],
            "is_wicket": bool(b["is_wicket"]),
            "wicket_type": b.get("wicket_type"),
        }
        for b in cycle_balls[-12:]
    ]
    return {
        "match_id": state["match_id"],
        "teams": [state["team_a"], state["team_b"]],
        "status": state["status"],
        "overs_per_innings": state["overs_per_innings"],
        "current_innings": state["current_innings"],
        "current_over": state["current_over"],
        "target": state["target"],
        "result": state["result"],
        "match_top_scorer": state["match_top_scorer"],
        "match_top_bowler": state["match_top_bowler"],
        "innings_1": state["innings_1"],
        "innings_2": state["innings_2"],
        "recent_balls": recent_balls,
    }


def _fallback_grounded_answer(question: str, state: dict) -> str:
    """Deterministic backup answerer if Gemini is unavailable; never guesses."""
    q = question.lower()
    if "top scorer" in q or "most runs" in q or "highest scorer" in q:
        top = state.get("match_top_scorer")
        if not top:
            return "No runs have been recorded in this match yet."
        return f"The top scorer is {top['name']} with {top['runs']} runs off {top['balls']} balls."
    if "top bowler" in q or "most wickets" in q:
        top = state.get("match_top_bowler")
        if not top:
            return "No bowling figures have been recorded in this match yet."
        return f"The leading bowler is {top['name']} with {top['wickets']} wicket(s) for {top['runs_conceded']} runs in {top['overs']} overs."
    if "score" in q or "run rate" in q:
        inn = state["innings_1"] if state["current_innings"] == 1 else state["innings_2"]
        return (
            f"{inn['batting_team']} are {inn['runs']}/{inn['wickets']} in {inn['overs']} overs "
            f"(run rate {inn['run_rate']})."
        )
    if "target" in q:
        if state["target"] is None:
            return "There is no target yet because the first innings is still in progress."
        return f"The target for {state['team_b']} is {state['target']} runs."
    return "I cannot answer that from the recorded match data."


async def answer_match_question(question: str, state: dict, cycle_balls: list[dict]) -> str:
    snapshot = build_ask_snapshot(state, cycle_balls)
    system = (
        "You are Krikbuzz Live's match stats assistant. "
        "STRICT RULES:\n"
        "1. Answer ONLY using facts and numbers explicitly present in MATCH_DATA.\n"
        "2. NEVER invent, estimate, or pull outside knowledge (no weather, venue, toss, "
        "career averages, past matches, or future predictions).\n"
        "3. If MATCH_DATA does not contain the answer, respond ONLY with: "
        "'I cannot answer that from the recorded match data.'\n"
        "4. Keep answers concise (1-2 sentences) and exact."
    )
    prompt = f"MATCH_DATA:\n{json.dumps(snapshot)}\n\nQUESTION: {question}"

    text = await _call_gemini(
        system,
        prompt,
        temperature=0.0,
        max_output_tokens=160,
        timeout_seconds=8.0,
    )
    if not text:
        return _fallback_grounded_answer(question, state)
    return text


@router.post("/{match_id}/ask")
async def ask_the_match(match_id: str, body: AskRequest):
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    match, cycle_balls = await simulator.fetch_match_and_cycle_balls(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Match not found")

    state = cricket.build_match_state(match, cycle_balls)
    answer = await answer_match_question(question, state, cycle_balls)
    return {"answer": answer}


# --- G2: AI Innings Summary with 3 highlights ---

async def handle_innings_summary(
    match_id: str, cycle: int, innings: int, innings_summary: dict
) -> None:
    system = (
        "You are a cricket analyst. Given one innings JSON summary, return JSON ONLY: "
        '{"highlights": ["point 1", "point 2", "point 3"]}. '
        "Each highlight must be 1 short factual sentence grounded ONLY in the provided stats."
    )
    raw = await _call_gemini(
        system,
        json.dumps(innings_summary),
        temperature=0.3,
        max_output_tokens=220,
        json_mode=True,
        timeout_seconds=8.0,
    )

    highlights: list[str] = []
    if raw:
        try:
            parsed = _parse_json_text(raw)
            if isinstance(parsed.get("highlights"), list):
                highlights = [str(h).strip() for h in parsed["highlights"][:3] if str(h).strip()]
        except Exception:
            highlights = []

    if len(highlights) < 3:
        top_bat = innings_summary.get("top_scorer")
        top_bowl = innings_summary.get("top_bowler")
        highlights = [
            f"{innings_summary['batting_team']} finished on {innings_summary['runs']}/{innings_summary['wickets']} in {innings_summary['overs']} overs (RR {innings_summary['run_rate']}).",
            (
                f"Top scorer: {top_bat['name']} made {top_bat['runs']} off {top_bat['balls']} balls."
                if top_bat
                else "No individual batting standout recorded."
            ),
            (
                f"Best bowler: {top_bowl['name']} took {top_bowl['wickets']} wicket(s) for {top_bowl['runs_conceded']} runs."
                if top_bowl
                else "No bowling standout recorded."
            ),
        ]

    payload = {
        "type": "innings_summary",
        "match_id": match_id,
        "cycle": cycle,
        "innings": innings,
        "batting_team": innings_summary["batting_team"],
        "score": f"{innings_summary['runs']}/{innings_summary['wickets']} ({innings_summary['overs']})",
        "highlights": highlights,
    }

    existing = [s for s in _innings_summaries.get(match_id, []) if s["cycle"] == cycle]
    existing = [s for s in existing if s["innings"] != innings]
    existing.append(payload)
    _innings_summaries[match_id] = existing

    await hub.broadcast(match_id, payload)


@router.get("/{match_id}/summaries")
async def get_innings_summaries(match_id: str):
    pool = db.get_pool()
    row = await pool.fetchrow(
        "SELECT current_cycle FROM matches WHERE id = $1", match_id
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Match not found")

    cycle = int(row["current_cycle"])
    summaries = [
        s for s in _innings_summaries.get(match_id, []) if s["cycle"] == cycle
    ]
    return {"summaries": summaries}