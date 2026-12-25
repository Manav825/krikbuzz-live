import asyncio
import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from fastapi import WebSocket


@dataclass(eq=False)
class WSClient:
    ws: WebSocket
    replaying: bool = False
    queue: deque[dict] = field(default_factory=deque)


class MatchWebSocketHub:
    def __init__(self) -> None:
        self._rooms: dict[str, set[WSClient]] = defaultdict(set)

    def client_count(self, match_id: str) -> int:
        return len(self._rooms.get(match_id, set()))

    async def connect(
        self,
        ws: WebSocket,
        match_id: str,
        since: int | None,
        fetch_missed_fn: Callable[[str, int], Awaitable[list[dict]]],
    ) -> WSClient:
        await ws.accept()
        client = WSClient(ws=ws, replaying=(since is not None))
        self._rooms[match_id].add(client)

        if since is not None:
            try:
                missed_balls = await fetch_missed_fn(match_id, since)
                last_sent_seq = since

                for ball in missed_balls:
                    await ws.send_text(json.dumps(ball))
                    seq = int(ball.get("seq", 0))
                    if seq > last_sent_seq:
                        last_sent_seq = seq

                # Drain live events buffered during replay; dedupe balls already sent
                while client.queue:
                    item = client.queue.popleft()
                    if item.get("type") == "ball":
                        seq = int(item.get("seq", 0))
                        if seq <= last_sent_seq:
                            continue
                        last_sent_seq = seq
                    await ws.send_text(json.dumps(item))

                client.replaying = False
            except Exception:
                self.disconnect(match_id, client)

        return client

    def disconnect(self, match_id: str, client: WSClient) -> None:
        room = self._rooms.get(match_id)
        if room is not None:
            room.discard(client)
            if not room:
                self._rooms.pop(match_id, None)

    async def broadcast(self, match_id: str, payload: dict) -> None:
        clients = list(self._rooms.get(match_id, set()))
        if not clients:
            return

        text = json.dumps(payload)
        dead: list[WSClient] = []

        async def _send_one(client: WSClient) -> None:
            if client.replaying:
                client.queue.append(payload)
                return
            try:
                await asyncio.wait_for(client.ws.send_text(text), timeout=2.0)
            except Exception:
                dead.append(client)

        await asyncio.gather(*(_send_one(c) for c in clients), return_exceptions=True)

        for client in dead:
            self.disconnect(match_id, client)


hub = MatchWebSocketHub()