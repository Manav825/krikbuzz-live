import argparse
import asyncio
import json
import os
import statistics
import sys
import time
import uuid

import httpx
import websockets
from dotenv import load_dotenv

load_dotenv()


def to_ws_url(http_base: str, match_id: str, since: int) -> str:
    ws_base = (
        http_base.rstrip("/")
        .replace("https://", "wss://")
        .replace("http://", "ws://")
    )
    return f"{ws_base}/ws?matchId={match_id}&since={since}"


async def run_verification(
    base_url: str, admin_email: str, admin_password: str, clients_n: int
) -> None:
    base_url = base_url.rstrip("/")
    run_id = uuid.uuid4().hex[:8]
    print("\n=== Krikbuzz Live Contract & Load Verifier ===")
    print(f"Target: {base_url} | WS Clients: {clients_n}\n")

    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        # 1. Health & Match Seed
        r = await client.get("/api/health")
        assert r.status_code == 200 and r.json().get("status") == "ok", (
            f"Health failed: {r.text}"
        )
        r = await client.get("/api/matches")
        assert r.status_code == 200 and any(
            m["id"] == "demo" for m in r.json()["matches"]
        ), "Demo match missing"
        print("[PASS] Health check & seeded demo match")

        # 2. M1 Auth & RBAC
        fan1_email = f"fan1_{run_id}@krikbuzz.live"
        fan2_email = f"fan2_{run_id}@krikbuzz.live"

        r = await client.post(
            "/api/auth/signup",
            json={
                "name": f"FanOne_{run_id}",
                "email": fan1_email,
                "password": "password123",
            },
        )
        assert r.status_code == 201, f"Fan1 signup failed: {r.status_code} {r.text}"
        fan1_token = r.json()["token"]

        r = await client.post(
            "/api/auth/signup",
            json={
                "name": f"FanTwo_{run_id}",
                "email": fan2_email,
                "password": "password123",
            },
        )
        assert r.status_code == 201, f"Fan2 signup failed: {r.status_code} {r.text}"
        fan2_token = r.json()["token"]

        r = await client.post(
            "/api/auth/login",
            json={"email": admin_email, "password": admin_password},
        )
        assert r.status_code == 200, (
            f"Admin login failed ({r.status_code}): check ADMIN_EMAIL/ADMIN_PASSWORD"
        )
        admin_token = r.json()["token"]

        fan1_headers = {"Authorization": f"Bearer {fan1_token}"}
        fan2_headers = {"Authorization": f"Bearer {fan2_token}"}
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        r = await client.get("/api/auth/me", headers=fan1_headers)
        assert r.status_code == 200 and r.json()["user"]["role"] == "fan"

        r_unauth = await client.post("/api/matches/demo/simulate")
        assert r_unauth.status_code == 401, (
            f"Expected 401 unauth simulate, got {r_unauth.status_code}"
        )

        r_forbid = await client.post(
            "/api/matches/demo/simulate", headers=fan1_headers
        )
        assert r_forbid.status_code == 403, (
            f"Expected 403 fan simulate, got {r_forbid.status_code}"
        )
        print("[PASS] M1 Auth, JWT verification, and admin RBAC (401/403)")

        # 3. M3: 50-Client WebSocket Fan-Out (<1s)
        match_state = (await client.get("/api/matches/demo")).json()["match"]
        start_seq = int(match_state["last_seq"])
        ws_url = to_ws_url(base_url, "demo", start_seq)

        sockets = await asyncio.gather(
            *[websockets.connect(ws_url, open_timeout=15) for _ in range(clients_n)]
        )
        try:
            seen_times: list[dict[int, float]] = [{} for _ in range(clients_n)]
            stop_event = asyncio.Event()

            async def reader(idx: int, ws):
                while not stop_event.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                        msg = json.loads(raw)
                        if msg.get("type") == "ball":
                            seen_times[idx][int(msg["seq"])] = time.perf_counter()
                    except asyncio.TimeoutError:
                        continue
                    except Exception:
                        break

            tasks = [asyncio.create_task(reader(i, ws)) for i, ws in enumerate(sockets)]
            await asyncio.sleep(0.15)

            t0 = time.perf_counter()
            sim_res = await client.post(
                "/api/matches/demo/simulate", headers=admin_headers
            )
            assert sim_res.status_code == 200, f"Admin simulate failed: {sim_res.text}"
            target_seq = int(sim_res.json()["ball"]["seq"])

            wait_deadline = time.perf_counter() + 3.0
            while time.perf_counter() < wait_deadline:
                if all(target_seq in st for st in seen_times):
                    break
                await asyncio.sleep(0.01)

            stop_event.set()
            await asyncio.gather(*tasks, return_exceptions=True)

            received_count = sum(1 for st in seen_times if target_seq in st)
            assert received_count == clients_n, (
                f"Only {received_count}/{clients_n} clients got seq {target_seq}"
            )

            recv_timestamps = [st[target_seq] for st in seen_times]
            fanout_spread_ms = (max(recv_timestamps) - min(recv_timestamps)) * 1000.0
            e2e_latencies_ms = [(ts - t0) * 1000.0 for ts in recv_timestamps]
            e2e_p50 = statistics.median(e2e_latencies_ms)
            e2e_max = max(e2e_latencies_ms)

            assert fanout_spread_ms < 1000.0, (
                f"WS fan-out spread exceeded 1000ms ({fanout_spread_ms:.1f}ms)"
            )
            print(
                f"[PASS] M3 {clients_n}-client WS fan-out for seq #{target_seq}: "
                f"fan-out spread={fanout_spread_ms:.1f}ms (<1000ms) | "
                f"full E2E p50={e2e_p50:.1f}ms, max={e2e_max:.1f}ms"
            )
        finally:
            await asyncio.gather(
                *(ws.close() for ws in sockets), return_exceptions=True
            )

        # 4. M3: Gapless Reconnect Replay (disconnect -> 3 balls -> reconnect ?since=X)
        replay_base_seq = target_seq
        expected_seqs = []
        for _ in range(3):
            sr = await client.post("/api/matches/demo/simulate", headers=admin_headers)
            assert sr.status_code == 200
            expected_seqs.append(int(sr.json()["ball"]["seq"]))

        replayed_seqs: list[int] = []
        async with websockets.connect(
            to_ws_url(base_url, "demo", replay_base_seq), open_timeout=15
        ) as ws:
            deadline = time.perf_counter() + 4.0
            while time.perf_counter() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.6)
                except asyncio.TimeoutError:
                    break
                msg = json.loads(raw)
                if msg.get("type") == "ball":
                    replayed_seqs.append(int(msg["seq"]))
                    if expected_seqs[-1] in replayed_seqs:
                        await asyncio.sleep(0.1)
                        break

        assert all(s > replay_base_seq for s in replayed_seqs), (
            f"Replayed stale seq: {replayed_seqs}"
        )
        assert len(replayed_seqs) == len(set(replayed_seqs)), (
            f"Duplicate seqs in replay: {replayed_seqs}"
        )
        assert replayed_seqs == sorted(replayed_seqs), (
            f"Out-of-order replay: {replayed_seqs}"
        )
        for es in expected_seqs:
            assert es in replayed_seqs, f"Missing seq {es} in replay {replayed_seqs}"
        print(
            f"[PASS] M3 Gapless WS reconnect replay: received {replayed_seqs} in strict order"
        )

        # 5. M4: Predictions Locking & Deduplication
        state = (await client.get("/api/matches/demo")).json()["match"]
        balls = (await client.get("/api/matches/demo/balls?since=0")).json()["balls"]
        cycle_balls = [b for b in balls if b["cycle"] == state["cycle"]]

        def find_unlocked_over(st, cb):
            if st["status"] == "completed":
                return None
            for inn in range(st["current_innings"], 3):
                for ov in range(1, st["overs_per_innings"] + 1):
                    if not any(b["innings"] == inn and b["over"] >= ov for b in cb):
                        return (inn, ov)
            return None

        target_over = find_unlocked_over(state, cycle_balls)
        attempts = 0
        while target_over is None and attempts < 10:
            await client.post("/api/matches/demo/simulate", headers=admin_headers)
            state = (await client.get("/api/matches/demo")).json()["match"]
            balls = (await client.get("/api/matches/demo/balls?since=0")).json()["balls"]
            cycle_balls = [b for b in balls if b["cycle"] == state["cycle"]]
            target_over = find_unlocked_over(state, cycle_balls)
            attempts += 1

        assert target_over is not None, "Could not find an unlocked over to test prediction"
        p_inn, p_ov = target_over

        r = await client.post(
            "/api/matches/demo/predictions",
            headers=fan1_headers,
            json={"innings": p_inn, "over": p_ov, "bucket": "6-10"},
        )
        assert r.status_code == 201, f"Prediction create failed: {r.status_code} {r.text}"

        # Duplicate prediction must return 409
        r_dup = await client.post(
            "/api/matches/demo/predictions",
            headers=fan1_headers,
            json={"innings": p_inn, "over": p_ov, "bucket": "11+"},
        )
        assert r_dup.status_code == 409, (
            f"Expected 409 duplicate prediction, got {r_dup.status_code}"
        )

        # Already-started over (innings 1, over 1) must return 409
        if any(b["innings"] == 1 and b["over"] >= 1 for b in cycle_balls):
            r_locked = await client.post(
                "/api/matches/demo/predictions",
                headers=fan2_headers,
                json={"innings": 1, "over": 1, "bucket": "0-5"},
            )
            assert r_locked.status_code == 409, (
                f"Expected 409 locked over, got {r_locked.status_code}"
            )

        r_lb = await client.get("/api/matches/demo/leaderboard")
        assert r_lb.status_code == 200 and "leaderboard" in r_lb.json()
        print(
            f"[PASS] M4 Over prediction (Inn {p_inn} Ov {p_ov}), duplicate lock (409), started-over lock (409)"
        )

        # 6. M5: Chat Moderation (422) & Sliding-Window Rate Limit (5/10s -> 429)
        r_abuse = await client.post(
            "/api/matches/demo/chat",
            headers=fan1_headers,
            json={"text": "You are such an idiot"},
        )
        assert r_abuse.status_code == 422, (
            f"Expected 422 moderated chat, got {r_abuse.status_code} {r_abuse.text}"
        )

        for i in range(5):
            r_ok = await client.post(
                "/api/matches/demo/chat",
                headers=fan2_headers,
                json={"text": f"Great match cheer #{i + 1}!"},
            )
            assert r_ok.status_code == 201, (
                f"Chat #{i + 1} failed: {r_ok.status_code} {r_ok.text}"
            )

        r_rl = await client.post(
            "/api/matches/demo/chat",
            headers=fan2_headers,
            json={"text": "Message #6 should be rate limited"},
        )
        assert r_rl.status_code == 429, (
            f"Expected 429 rate limit on 6th msg, got {r_rl.status_code}"
        )
        print("[PASS] M5 Chat moderation (422) and rate limit 5/10s (429)")

        # 7. M6: Grounded Ask the Match (In-scope + Out-of-scope Refusal)
        r_in = await client.post(
            "/api/matches/demo/ask",
            json={"question": "Who is the top scorer?"},
        )
        assert r_in.status_code == 200 and len(r_in.json().get("answer", "")) > 5

        r_out = await client.post(
            "/api/matches/demo/ask",
            json={"question": "What is the weather forecast at the stadium today?"},
        )
        ans_out = r_out.json().get("answer", "")
        assert r_out.status_code == 200 and (
            "cannot answer" in ans_out.lower()
            or "not" in ans_out.lower()
            or "recorded match data" in ans_out.lower()
        ), f"Out-of-scope question was not cleanly refused: {ans_out}"
        print("[PASS] M6 Grounded Ask the Match")
        print(f"       In-scope:     {r_in.json()['answer']}")
        print(f"       Out-of-scope: {ans_out}")

    print("\nALL CONTRACT & 50-CLIENT LOAD CHECKS PASSED!\n")


def main():
    parser = argparse.ArgumentParser(
        description="Krikbuzz Live contract & 50-client WS load verifier"
    )
    parser.add_argument(
        "--url", default="http://127.0.0.1:8000", help="Backend base URL"
    )
    parser.add_argument(
        "--admin-email", default=os.getenv("ADMIN_EMAIL", "admin@krikbuzz.live")
    )
    parser.add_argument(
        "--admin-password", default=os.getenv("ADMIN_PASSWORD", "admin123")
    )
    parser.add_argument(
        "--clients", type=int, default=50, help="Concurrent WebSocket clients"
    )
    args = parser.parse_args()

    try:
        asyncio.run(
            run_verification(
                args.url, args.admin_email, args.admin_password, args.clients
            )
        )
    except AssertionError as exc:
        print(f"\n[FAIL] {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()