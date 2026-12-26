# Krikbuzz Live Architecture

## System Diagram

```text
+-----------------------------------------------------------------------+
|  Browser / Mobile PWA (React 19 + Vite + Tailwind + Service Worker)   |
|  - Live Scoreboard, Expandable Ball Feed, Predictions, Chat, Ask AI   |
|  - localStorage offline snapshot + lastSeqRef sequence tracker        |
+---------------------+-------------------------------+-----------------+
                      | HTTPS (REST + JWT Bearer)     | WSS (/ws?matchId=demo&since=N)
                      v                               v
+-----------------------------------------------------------------------+
|  FastAPI Unified Server (Python 3.13 + Uvicorn on Render)             |
|  - Serves compiled React SPA (frontend/dist) + /api/* + /ws           |
|  - auth.py: JWT + bcrypt RBAC (fan / admin) + startup admin upsert    |
|  - simulator.py: Always-live 5-over demo loop (~2.8s/ball)            |
|  - cricket.py: Pure deterministic scorecard & legal-ball engine       |
|  - ws_hub.py: Concurrent asyncio.gather fan-out + REPLAYING buffer    |
|  - predictions.py: Over lock (409) + transactional scoring (10/3/0)   |
|  - chat.py: Sliding-window rate limit (5/10s -> 429) + moderation     |
|  - ai_service.py: Non-blocking commentary + grounded Ask the Match    |
+------------------+----------------------------------+-----------------+
                   | asyncpg connection pool          | Async HTTPS
                   v                                  v
+-------------------------------+    +----------------------------------+
|  PostgreSQL (Neon)            |    |  LLM Layer (Primary + Failover)  |
|  - users                      |    |  1. Gemini (gemini-3.5-flash-lite)|
|  - matches                    |    |  2. Groq (openai/gpt-oss-20b)    |
|  - balls (BIGSERIAL seq)      |    |  3. Deterministic Python fallback|
|  - predictions (UNIQUE lock)  |    +----------------------------------+
|  - chat_messages              |
+-------------------------------+
```

## Data Model (PostgreSQL)

- **`users`**: `id`, `name`, `email` (`UNIQUE`), `password_hash` (bcrypt), `role` (`fan` | `admin`), `created_at`
  - Seeded admin uses `INSERT ... ON CONFLICT (email) DO UPDATE` on startup so environment password updates stay synced with the database.
- **`matches`**: `id` (`demo`), `team_a`, `team_b`, `overs_per_innings`, `current_cycle`, `status`, `created_at`
- **`balls`**: `seq` (`BIGSERIAL` primary key), `match_id`, `cycle`, `innings`, `over_number`, `ball_in_over`, `batter`, `bowler`, `runs_batter`, `runs_extras`, `total_runs`, `extra_type`, `is_legal`, `is_wicket`, `wicket_type`, `commentary`, `created_at`
  - Indexed on `(match_id, cycle, seq)` for fast replay queries (`WHERE match_id = $1 AND seq > $2 ORDER BY seq ASC`).
- **`predictions`**: `id`, `match_id`, `cycle`, `user_id`, `innings`, `over_number`, `bucket` (`0-5` | `6-10` | `11+`), `points_awarded`, `scored`, `created_at`
  - Database-level `UNIQUE (match_id, cycle, user_id, innings, over_number)` prevents duplicate predictions even under concurrent requests.
- **`chat_messages`**: `id`, `match_id`, `user_id`, `user_name`, `text`, `created_at`

## Core Data Flows

### 1. Gapless Reconnect Replay
1. Each delivery is persisted to `balls` first so Postgres assigns a strictly increasing `BIGSERIAL` `seq` before anything is broadcast.
2. The frontend tracks the highest processed `seq` in `lastSeqRef` and mirrors match state to `localStorage`.
3. On reconnect, the client opens `WS /ws?matchId=demo&since=<lastSeq>`.
4. `MatchWebSocketHub.connect` registers the client in the room with `replaying=True` (using `@dataclass(eq=False)` so `WSClient` remains hashable inside the room `set`).
5. While Postgres fetches missed rows (`seq > since`), any new live broadcasts for that match are appended to the client's per-socket `deque` instead of being sent out of order.
6. After all missed rows are sent in ascending `seq` order, the hub drains `client.queue`, dropping any buffered ball with `seq <= last_sent_seq`, and flips `replaying=False`.

### 2. Concurrent Sub-Second Fan-Out
- `MatchWebSocketHub.broadcast` serializes the payload to JSON once per event, then dispatches all sends concurrently with `asyncio.gather` and a 2.0s per-client timeout so one stalled mobile connection never blocks other fans.
- Dead sockets are pruned after the broadcast pass. Verified at 14.0ms fan-out spread across 50 concurrent WebSocket clients.

### 3. Over Prediction Locking & Transactional Scoring
- Submitting a prediction checks whether any ball has already been recorded for `(match_id, cycle, innings, over_number)` (returning `409 Conflict` if the over started) and enforces one pick per user per over via both app validation and the Postgres `UNIQUE` constraint (`409 Conflict`).
- When the 6th legal ball completes an over (or the innings ends), `simulator.py` invokes `predictions.score_over_predictions`, which sums total runs in that over, maps to `0-5` / `6-10` / `11+`, awards `10` (exact), `3` (adjacent bucket), or `0` inside a single DB transaction, and broadcasts the updated leaderboard over WebSocket.

### 4. Grounded AI & Quota Protection
- **Non-blocking commentary:** Spawned with `asyncio.create_task` after the ball event is already pushed to WebSocket clients. Receives only that single ball's structured fields (no match history or totals) and emits a separate `{"type": "commentary", "seq": ...}` patch once ready.
- **Zero-hallucination Ask the Match:** `cricket.build_match_state` computes exact runs, wickets, overs, batting/bowling cards, top scorer, top bowler, and recent overs in Python. The LLM receives only this JSON snapshot at `temperature=0.0` and must refuse questions outside the recorded data (such as stadium weather, pitch reports, or career records).
- **Rate-limit-first chat safety:** The per-user sliding window (`5` messages per `10` seconds -> `429`) runs before regex screening and LLM moderation (`422`), preventing spammers from burning API quota.
- **Failover & idle gating:** Active-viewer tracking pauses background commentary when no client is watching, and `429` or timeout responses fail over automatically from Gemini (`gemini-3.5-flash-lite`) to Groq (`openai/gpt-oss-20b`), with a deterministic Python fallback if both providers fail.

## Design Trade-offs

| Decision | Benefit | Trade-off |
| :--- | :--- | :--- |
| Unified SPA + API deploy on Render | Single origin eliminates CORS friction, supports native `wss://`, and lets automated tests and browser users hit one URL | Free Render instance sleeps after 15 minutes of inactivity (~30s cold wake-up) |
| Pure derived scoreboard (`cricket.py`) | Zero state drift on wides, no-balls, run-outs, or replays because Postgres ball rows are the single source of truth | Recomputes match state from current cycle's balls on REST fetches (fast for 5-over cycles; would need incremental snapshots for 50-over ODI scale) |
| In-memory WS hub & rate limiter | Simple deployment, zero extra infrastructure, 14ms 50-client fan-out spread | State is process-local; does not coordinate across multiple backend replicas |
| Active-viewer gating + Gemini-to-Groq failover | Prevents 24/7 simulator from exhausting Gemini's 15 RPM free cap while keeping interactive Q&A and moderation responsive | Slight stylistic variance when traffic fails over between Gemini and Groq |

## Scaling to 100,000 Concurrent Fans

### What Breaks First
1. **Single-process WebSocket gateway (OS sockets, RAM, event loop):** One Uvicorn worker cannot maintain 100,000 concurrent TLS WebSocket connections or write 100,000 frames inside a 1-second window.
2. **PostgreSQL reconnect storms:** If a cellular tower or CDN hiccups, tens of thousands of clients reconnecting simultaneously with `?since=seq` would trigger a thundering herd of Postgres reads and exhaust connection pools.
3. **Process-local rate limiting & LLM quotas:** In-memory sliding windows lose global accuracy across multiple API nodes, and thousands of fans asking questions or chatting simultaneously would overwhelm per-key LLM rate limits.

### How to Scale It
1. **Horizontal WS Gateways + Redis Pub/Sub:** Split the ball simulator/ingest writer from stateless WebSocket fan-out nodes behind an L4/L7 load balancer. Publish each committed ball once to a **Redis Pub/Sub** channel (`match:demo`) or Kafka/NATS topic so every gateway node fans out to its local subset of sockets (e.g., 10k to 20k connections per node).
2. **Redis Ring Buffer + Read Replicas + PgBouncer:** Keep the latest computed scoreboard snapshot and the last 100 balls per match in **Redis** (`ZSET` keyed by `seq`). Serve `99%` of reconnect replays directly from Redis memory, only falling back to Postgres read replicas (behind PgBouncer) for deep historical catch-up.
3. **Distributed Rate Limiting & AI Caching:** Move chat rate limiting to Redis (sliding window Lua script), cache frequent `/ask` answers keyed by `(match_id, last_seq, normalized_question)`, and run a lightweight local toxicity classifier ahead of LLM moderation so only ambiguous messages hit an external model.