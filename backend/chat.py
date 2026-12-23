import re
import time
from collections import defaultdict, deque
from typing import Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

import auth
import db
from ws_hub import hub

router = APIRouter(prefix="/api/matches", tags=["chat"])

RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW_SECONDS = 10.0

# Sliding window timestamps per user_id
_user_timestamps: dict[int, deque[float]] = defaultdict(deque)

# Fast deterministic safety net; Step 6 plugs Gemini AI moderation into `moderate_fn`
_BLOCKED_PATTERN = re.compile(
    r"\b(fuck|shit|bitch|asshole|bastard|slur|kill yourself|idiot|moron|stupid fool)\b",
    re.IGNORECASE,
)

# Async hook: returns (is_allowed: bool, reason: str)
moderate_fn: Callable[[str], Awaitable[tuple[bool, str]]] | None = None


class ChatMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500)


def check_rate_limit(user_id: int) -> bool:
    """Allow up to 5 messages per 10 seconds per user (sliding window)."""
    now = time.monotonic()
    window = _user_timestamps[user_id]

    while window and (now - window[0]) >= RATE_LIMIT_WINDOW_SECONDS:
        window.popleft()

    if len(window) >= RATE_LIMIT_MAX:
        return False

    window.append(now)
    return True


def _local_moderation_check(text: str) -> tuple[bool, str]:
    if _BLOCKED_PATTERN.search(text):
        return False, "Abusive or profane language detected"
    return True, "ok"


@router.get("/{match_id}/chat")
async def get_recent_chat(match_id: str, limit: int = Query(default=50, ge=1, le=100)):
    pool = db.get_pool()
    exists = await pool.fetchval("SELECT 1 FROM matches WHERE id = $1", match_id)
    if not exists:
        raise HTTPException(status_code=404, detail="Match not found")

    rows = await pool.fetch(
        """
        SELECT id, match_id, user_id, user_name, text, created_at
        FROM chat_messages
        WHERE match_id = $1
        ORDER BY id DESC
        LIMIT $2
        """,
        match_id,
        limit,
    )

    messages = [
        {
            "type": "chat",
            "id": r["id"],
            "match_id": r["match_id"],
            "user_id": r["user_id"],
            "user_name": r["user_name"],
            "text": r["text"],
            "created_at": r["created_at"].isoformat(),
        }
        for r in reversed(rows)
    ]
    return {"messages": messages}


@router.post("/{match_id}/chat", status_code=status.HTTP_201_CREATED)
async def post_chat_message(
    match_id: str,
    body: ChatMessageRequest,
    user: dict = Depends(auth.get_current_user),
):
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    pool = db.get_pool()
    exists = await pool.fetchval("SELECT 1 FROM matches WHERE id = $1", match_id)
    if not exists:
        raise HTTPException(status_code=404, detail="Match not found")

    # 1. Enforce rate limit BEFORE calling AI moderation or writing to DB
    if not check_rate_limit(user["id"]):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded: max 5 messages per 10 seconds",
        )

    # 2. Fast local check, then AI moderation (blocks abuse with HTTP 422)
    allowed, reason = _local_moderation_check(text)
    if allowed and moderate_fn is not None:
        allowed, reason = await moderate_fn(text)

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Message blocked by moderation: {reason}",
        )

    # 3. Store and broadcast to everyone watching the match
    row = await pool.fetchrow(
        """
        INSERT INTO chat_messages (match_id, user_id, user_name, text)
        VALUES ($1, $2, $3, $4)
        RETURNING id, match_id, user_id, user_name, text, created_at
        """,
        match_id,
        user["id"],
        user["name"],
        text,
    )

    payload = {
        "type": "chat",
        "id": row["id"],
        "match_id": row["match_id"],
        "user_id": row["user_id"],
        "user_name": row["user_name"],
        "text": row["text"],
        "created_at": row["created_at"].isoformat(),
    }
    await hub.broadcast(match_id, payload)
    return {"message": payload}