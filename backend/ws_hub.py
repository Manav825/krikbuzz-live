import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from fastapi import WebSocket


@dataclass(eq=False)
class ClientConnection:
    ws: WebSocket
    replaying: bool = False
    pending: list[dict] = field(default_factory=list)


class MatchHub:
    """Manages WebSocket rooms per match with gap-free reconnect replay."""

    def __init__(self) -> None:
        self.rooms: dict[str, set[ClientConnection]] = defaultdict(set)

    async def connect(
        self,
        ws: WebSocket,
        match_id: str,
        since: int | None,
        fetch_missed_fn: Callable[[str, int], Awaitable[list[dict]]],
    ) -> ClientConnection:
        await ws.accept()

        client = ClientConnection(ws=ws, replaying=(since is not None))
        self.rooms[match_id].add(client)

        if since is None:
            return client

        try:
            missed_balls = await fetch_missed_fn(match_id, since)
            high_water = since

            for ball in missed_balls:
                await ws.send_json(ball)
                if ball["seq"] > high_water:
                    high_water = ball["seq"]

            # Drain any live messages that arrived while we queried/replayed
            while client.pending:
                queued = client.pending
                client.pending = []
                for msg in queued:
                    if msg.get("type") == "ball":
                        if msg["seq"] <= high_water:
                            continue
                        high_water = msg["seq"]
                    await ws.send_json(msg)

            client.replaying = False
            return client
        except Exception:
            self.disconnect(match_id, client)
            raise

    def disconnect(self, match_id: str, client: ClientConnection) -> None:
        room = self.rooms.get(match_id)
        if room:
            room.discard(client)
            if not room:
                self.rooms.pop(match_id, None)

    async def broadcast(self, match_id: str, message: dict) -> None:
        clients = list(self.rooms.get(match_id, ()))
        if not clients:
            return

        live_clients: list[ClientConnection] = []
        for client in clients:
            if client.replaying:
                client.pending.append(message)
            else:
                live_clients.append(client)

        if live_clients:
            await asyncio.gather(
                *(self._send_safe(match_id, client, message) for client in live_clients),
                return_exceptions=True,
            )

    async def _send_safe(
        self, match_id: str, client: ClientConnection, message: dict
    ) -> None:
        try:
            await asyncio.wait_for(client.ws.send_json(message), timeout=2.0)
        except Exception:
            self.disconnect(match_id, client)

    def client_count(self, match_id: str) -> int:
        return len(self.rooms.get(match_id, ()))


hub = MatchHub()