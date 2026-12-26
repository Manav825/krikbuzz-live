# Krikbuzz Live

Real-time cricket match centre with live WebSocket ball streaming, gapless reconnect replay, over predictions with automatic leaderboard scoring, rate-limited AI-moderated fan chat, grounded AI match Q&A, voice queries, and an offline PWA scorecard.

## Live Deployment

- **Frontend:** `https://krikbuzz-live-fawn.vercel.app/`
- **Backend API & Docs:** `https://krikbuzz-live-api-opbu.onrender.com/docs`
- **Live Match:** `demo` (auto-simulating continuous 5-over India vs Australia cycles)
- **Demo Fan Account:** Sign up on the page in 5 seconds (any email + 4+ char password)

## Tech Stack

- **Backend:** Python 3.13, FastAPI, `asyncpg`, PostgreSQL (Neon), Native WebSockets, `PyJWT`, `bcrypt`
- **AI Layer:** Google Gemini (`gemini-3.5-flash-lite` via `google-genai`) with automatic cloud failover to Groq (`openai/gpt-oss-20b`), active-viewer quota gating, and deterministic fallbacks
- **Frontend:** React 19, Vite, Tailwind CSS v4, Web Speech API (Voice Q&A + TTS), Service Worker + `localStorage` offline PWA cache
- **Verification:** `pytest` unit tests (cricket math + AI guardrails) and `verify_live.py` (50-client WS load test + full REST/WS contract suite)

## Architecture & Key Engineering Decisions

1. **Gapless WebSocket Reconnect Replay (`backend/ws_hub.py`, `frontend/src/useMatchSocket.js`):**
   - Every delivery receives a monotonically increasing `BIGSERIAL` `seq` in PostgreSQL.
   - Reconnecting clients pass `?matchId=demo&since=<lastSeq>`. The hub puts the socket in a `REPLAYING` state, buffers any concurrent live broadcasts in a per-client queue, replays all missed rows from Postgres in ascending `seq` order, flushes queued events with `seq > last_replayed_seq`, and flips to `LIVE` with zero gaps or duplicates.
2. **Deterministic Cricket Engine (`backend/cricket.py`):**
   - Scoreboard state (overs, legal balls, run rate, target, batting/bowling cards, top performers) is derived purely from stored ball records in Python. Wides and no-balls add runs without incrementing legal ball count.
3. **Transactional Over Predictions (`backend/predictions.py`):**
   - Predictions (`0-5`, `6-10`, `11+`) lock the moment the first ball of that over is recorded (`409 Conflict`). One pick per fan per over is enforced by both application checks and a Postgres `UNIQUE` constraint.
   - On over completion, pending predictions are scored transactionally (`10` exact / `3` adjacent / `0` otherwise) and the updated leaderboard is pushed over WebSocket.
4. **Two-Layer Chat Safety & Sliding-Window Rate Limit (`backend/chat.py`):**
   - Per-user sliding window (`5` messages / `10s` -> `429`) executes **before** moderation or DB writes so spammers cannot exhaust LLM quota.
   - Messages pass a fast regex guard followed by JSON-mode LLM moderation (`422` on abuse while allowing normal sports banter).
5. **Non-Blocking, Zero-Hallucination AI (`backend/ai_service.py`):**
   - **Ball commentary:** Triggered via `asyncio.create_task` *after* the ball is saved and broadcast; receives only that single ball's fields and pushes a follow-up `"type": "commentary"` update keyed by `seq`.
   - **Ask the Match:** Feeds only pre-computed deterministic stats from `cricket.build_match_state` at `temperature=0.0` with a strict refusal rule for missing context (weather, venue, toss, career stats).
   - **Quota protection & failover:** Active-viewer gating drops idle 24/7 LLM calls to zero, background commentary is paced to reserve interactive headroom, and `429` or timeout responses fail over automatically from Gemini to Groq.

## API & WebSocket Summary

| Endpoint | Auth | Purpose |
| :--- | :--- | :--- |
| `POST /api/auth/signup`, `POST /api/auth/login`, `GET /api/auth/me` | Public / JWT | Fan signup/login and seeded admin login |
| `GET /api/matches`, `GET /api/matches/:id` | Public | List matches and full computed scoreboard |
| `GET /api/matches/:id/balls?since=N` | Public | Ordered deliveries after sequence `N` |
| `POST /api/matches/:id/simulate` | Admin | Manually bowl the next delivery |
| `WS /ws?matchId=demo&since=N` | Public | Live ball, commentary, chat, leaderboard, and innings summary stream with replay |
| `POST /api/matches/:id/predictions`, `GET /api/matches/:id/leaderboard` | Fan / Public | Submit over bucket prediction (`409` if locked/duplicate) and view rankings |
| `GET /api/matches/:id/chat`, `POST /api/matches/:id/chat` | Public / Fan | Recent chat and rate-limited (`429`), moderated (`422`) posting |
| `POST /api/matches/:id/ask`, `GET /api/matches/:id/summaries` | Public | Grounded match Q&A and 3-highlight AI innings summaries |

## Bonus Features

- **Offline PWA Scorecard:** Service Worker (`frontend/public/sw.js`) caches the app shell while `useMatchSocket.js` snapshots the scoreboard, recent balls, and leaderboard to `localStorage`. Going offline keeps the scorecard readable and replays missed deliveries automatically upon reconnect.
- **Voice "Ask the Match":** Chrome/Edge Web Speech API microphone capture directly queries `/api/matches/:id/ask`, with an optional Read-Aloud toggle via `speechSynthesis`.
- **Wicket Push Notifications:** Optional header toggle triggers browser notifications on every live wicket event.

## Local Setup

### 1. Backend
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill DATABASE_URL, JWT_SECRET, ADMIN_*, GEMINI_API_KEY, GROQ_API_KEY
uvicorn main:app --reload --port 8000