from __future__ import annotations

import asyncio
import uuid
from typing import Protocol


class SocketLike(Protocol):
    async def accept(self) -> None: ...

    async def send_json(self, data: dict) -> None: ...


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[uuid.UUID, set[SocketLike]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, event_id: uuid.UUID, socket: SocketLike) -> None:
        await socket.accept()
        async with self._lock:
            self._rooms.setdefault(event_id, set()).add(socket)

    async def disconnect(self, event_id: uuid.UUID, socket: SocketLike) -> None:
        async with self._lock:
            room = self._rooms.get(event_id)
            if room is None:
                return
            room.discard(socket)
            if not room:
                self._rooms.pop(event_id, None)

    async def broadcast(self, event_id: uuid.UUID, payload: dict) -> int:
        async with self._lock:
            room = list(self._rooms.get(event_id, ()))
        if not room:
            return 0
        dead: list[SocketLike] = []
        delivered = 0
        for socket in room:
            try:
                await socket.send_json(payload)
            except Exception:
                dead.append(socket)
            else:
                delivered += 1
        if dead:
            await self._prune(event_id, dead)
        return delivered

    async def _prune(self, event_id: uuid.UUID, dead: list[SocketLike]) -> None:
        async with self._lock:
            room = self._rooms.get(event_id)
            if room is None:
                return
            for socket in dead:
                room.discard(socket)
            if not room:
                self._rooms.pop(event_id, None)

    def connection_count(self, event_id: uuid.UUID) -> int:
        return len(self._rooms.get(event_id, ()))


manager = ConnectionManager()
