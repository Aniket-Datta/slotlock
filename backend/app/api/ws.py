from __future__ import annotations

import asyncio
import uuid

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.core.security import decode_access_token
from app.realtime.manager import manager

router = APIRouter()

HEARTBEAT_SECONDS = 30.0


def _is_authenticated(token: str | None) -> bool:
    if not token:
        return False
    try:
        payload = decode_access_token(token)
    except jwt.PyJWTError:
        return False
    return bool(payload.get("sub"))


@router.websocket("/ws/events/{event_id}")
async def seat_events_socket(
    websocket: WebSocket, event_id: uuid.UUID, token: str | None = None
) -> None:
    if not _is_authenticated(token):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await manager.connect(event_id, websocket)
    try:
        await websocket.send_json({"type": "connected", "event_id": str(event_id)})
        while True:
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                try:
                    await websocket.send_json({"type": "ping"})
                except Exception:
                    break
    except WebSocketDisconnect:
        pass
    finally:
        await manager.disconnect(event_id, websocket)
