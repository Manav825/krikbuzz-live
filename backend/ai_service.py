import asyncio
import json
import os
import random
import re
import time

import httpx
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

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip()
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

# Quota & idle guards: 0 LLM calls when nobody is watching; paced commentary when live
COMMENTARY_MIN_INTERVAL_SECONDS = 6.0
COMMENTARY_EVENT_INTERVAL_SECONDS = 3.0
ACTIVE_VIEWER_WINDOW_SECONDS = 60.0
QUOTA_BACKOFF_SECONDS = 45.0

router = APIRouter(prefix="/api/matches", tags=["ai"])

_gemini_client: genai.Client | None = None
_http_client: httpx.AsyncClient | None = None
_innings_summaries: dict[str, list[dict]] = {}
_last_activity: dict[str, float] = {}
_last_commentary_llm_ts: float = 0.0
_gemini_backoff_until: float = 0.0
_groq_backoff_until: float = 0.0


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=400)


def touch_activity(match_id: str) -> None:
    """Track active viewers so idle 24/7 loops don't burn LLM quota."""
    _last_activity[match_id] = time.monotonic()


def _is_match_active(match_id: str) -> bool:
    if hub.client_count(match_id) > 0:
        return True
    last_seen = _last_activity.get(match_id, 0.0)
    return (time.monotonic() - last_seen) <= ACTIVE_VIEWER_WINDOW_SECONDS


def _get_gemini_client() -> genai.Client | None:
    global _gemini_client
    if not GEMINI_API_KEY or GEMINI_API_KEY == "your-gemini-api-key-here":
        return None
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=GEMINI_API_KEY)
    return _gemini_client


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=10.0)
    return _http_client


async def close_ai_client() -> None:
    global _gemini_client, _http_client
    if _gemini_client is not None:
        try:
            await _gemini_client.aio.aclose()
        except Exception:
            pass
        _gemini_client = None
    if _http_client is not None:
        try:
            await _http_client.aclose()
        except Exception:
            pass
        _http_client = None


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
    global _gemini_backoff_until
    client = _get_gemini_client()
    if client is None or time.monotonic() < _gemini_backoff_until:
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
        err_text = str(exc)
        if "429" in err_text or "RESOURCE_EXHAUSTED" in err_text:
            _gemini_backoff_until = time.monotonic() + QUOTA_BACKOFF_SECONDS
            print(
                f"[ai_service] Gemini 429 hit; failing over to Groq for {int(QUOTA_BACKOFF_SECONDS)}s"
            )
        else:
            print(f"[ai_service] Gemini call failed: {exc}")
        return None


async def _call_groq(
    system_instruction: str,
    prompt: str,
    *,
    temperature: float = 0.0,
    max_output_tokens: int = 200,
    json_mode: bool = False,
    timeout_seconds: float = 8.0,
) -> str | None:
    global _groq_backoff_until
    if not GROQ_API_KEY or time.monotonic() < _groq_backoff_until:
        return None

    payload: dict = {
        "model": GROQ_MODEL,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_completion_tokens": max(max_output_tokens * 3, 512),
    }
    if "gpt-oss" in GROQ_MODEL:
        payload["reasoning_effort"] = "low"
        payload["reasoning_format"] = "hidden"
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        client = _get_http_client()
        resp = await client.post(
            GROQ_CHAT_URL,
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout_seconds,
        )
        if resp.status_code == 429:
            _groq_backoff_until = time.monotonic() + QUOTA_BACKOFF_SECONDS
            print(f"[ai_service] Groq 429 hit; backing off for {int(QUOTA_BACKOFF_SECONDS)}s")
            return None
        resp.raise_for_status()
        data = resp.json()
        content = (
            data.get("choices", [{}])[0].get("message", {}).get("content") or ""
        ).strip()
        return content or None
    except Exception as exc:
        print(f"[ai_service] Groq call failed: {exc}")
        return None


async def _call_llm(
    system_instruction: str,
    prompt: str,
    *,
    temperature: float = 0.0,
    max_output_tokens: int = 200,
    json_mode: bool = False,
    timeout_seconds: float = 8.0,
) -> str | None:
    """Primary: Gemini. Automatic cloud failover: Groq."""
    text = await _call_gemini(
        system_instruction,
        prompt,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        json_mode=json_mode,
        timeout_seconds=timeout_seconds,
    )
    if text:
        return text

    return await _call_groq(
        system_instruction,
        prompt,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        json_mode=json_mode,
        timeout_seconds=timeout_seconds,
    )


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
        return random.choice([
            f"WICKET! {bowler} strikes — {batter} departs ({wtype}).",
            f"OUT! {batter} is gone ({wtype}) off {bowler}'s delivery.",
        ])
    if ball["extra_type"] == "wide":
        return f"Strays down the leg side — wide from {bowler}, {ball['total_runs']} extra."
    if ball["extra_type"] == "noball":
        return f"Overstepped! No-ball from {bowler}, {ball['total_runs']} run(s) off the ball."
    runs = ball["runs_batter"]
    if runs == 6:
        return random.choice([
            f"SIX! {batter} launches {bowler} clean over the boundary!",
            f"HUGE SIX! {batter} clears the rope with ease off {bowler}.",
        ])
    if runs == 4:
        return random.choice([
            f"FOUR! {batter} threads the gap crisply off {bowler}.",
            f"BOUNDARY! {batter} punches {bowler} away for four.",
        ])
    if runs == 0:
        return random.choice([
            f"Dot ball — {bowler} hits a tight line to keep {batter} quiet.",
            f"No run as {batter} defends solidly back to {bowler}.",
            f"Tight delivery from {bowler}, {batter} can't beat the infield.",
        ])
    if runs == 1:
        return random.choice([
            f"{batter} taps {bowler} into the gap for a quick single.",
            f"Worked away off the pads for one run by {batter}.",
        ])
    return f"{batter} pushes into the outfield off {bowler} and comes back for {runs}."


def _should_use_llm_for_ball(ball: dict) -> bool:
    global _last_commentary_llm_ts
    if not _is_match_active(ball["match_id"]):
        return False

    now = time.monotonic()
    min_gap = (
        COMMENTARY_EVENT_INTERVAL_SECONDS
        if ball["is_wicket"] or ball["runs_batter"] in (4, 6)
        else COMMENTARY_MIN_INTERVAL_SECONDS
    )
    if (now - _last_commentary_llm_ts) < min_gap:
        return False

    _last_commentary_llm_ts = now
    return True


async def generate_ball_commentary(ball: dict) -> str:
    if not _should_use_llm_for_ball(ball):
        return _fallback_ball_commentary(ball)

    ball_only = build_ball_commentary_input(ball)
    system = (
        "You are a live cricket commentator. Write exactly ONE short, vivid sentence "
        "(max 22 words) describing this single ball. Use ONLY the facts in the JSON. "
        "Do NOT mention match totals, scores, targets, or anything not in the JSON."
    )
    text = await _call_llm(
        system,
        json.dumps(ball_only),
        temperature=0.6,
        max_output_tokens=60,
        timeout_seconds=6.0,
    )
    if not text:
        return _fallback_ball_commentary(ball)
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
    raw = await _call_llm(
        system,
        f"Chat message: {json.dumps(text)}",
        temperature=0.0,
        max_output_tokens=80,
        json_mode=True,
        timeout_seconds=4.0,
    )
    if not raw:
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
    """Deterministic backup answerer if both LLM providers are unavailable; never guesses."""
    q = question.lower()
    if "top scorer" in q or "most runs" in q or "highest scorer" in q or "best batter" in q:
        top = state.get("match_top_scorer")
        if not top:
            return "No runs have been recorded in this match yet."
        return f"The top scorer is {top['name']} with {top['runs']} runs off {top['balls']} balls."
    if "top bowler" in q or "best bowler" in q or "most wickets" in q or "leading bowler" in q:
        top = state.get("match_top_bowler")
        if not top:
            return "No bowling figures have been recorded in this match yet."
        return f"The best bowler so far is {top['name']} with {top['wickets']} wicket(s) for {top['runs_conceded']} runs in {top['overs']} overs."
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

    text = await _call_llm(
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
    touch_activity(match_id)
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
    highlights: list[str] = []
    if _is_match_active(match_id):
        system = (
            "You are a cricket analyst. Given one innings JSON summary, return JSON ONLY: "
            '{"highlights": ["point 1", "point 2", "point 3"]}. '
            "Each highlight must be 1 short factual sentence grounded ONLY in the provided stats."
        )
        raw = await _call_llm(
            system,
            json.dumps(innings_summary),
            temperature=0.3,
            max_output_tokens=220,
            json_mode=True,
            timeout_seconds=8.0,
        )
        if raw:
            try:
                parsed = _parse_json_text(raw)
                if isinstance(parsed.get("highlights"), list):
                    highlights = [
                        str(h).strip() for h in parsed["highlights"][:3] if str(h).strip()
                    ]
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
    touch_activity(match_id)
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