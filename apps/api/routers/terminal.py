"""Nexus OS — Terminal Router"""
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
router = APIRouter()

@router.websocket("/ws/{session_id}")
async def terminal_websocket(websocket: WebSocket, session_id: str):
    await websocket.accept()
    try:
        while True:
            data = await websocket.receive_text()
            await websocket.send_text(f"[Terminal {session_id}] $ {data}\r\n")
    except WebSocketDisconnect:
        pass
