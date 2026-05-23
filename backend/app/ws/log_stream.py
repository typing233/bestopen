import json
import uuid
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import redis.asyncio as aioredis

from app.database import get_db
from app.models import BuildJob
from app.config import settings

ws_router = APIRouter()


@ws_router.websocket("/tools/build/{job_id}/logs")
async def build_log_ws(
    websocket: WebSocket,
    job_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    await websocket.accept()

    result = await db.execute(select(BuildJob).where(BuildJob.id == job_id))
    job = result.scalar_one_or_none()

    if not job:
        await websocket.send_json({"type": "error", "message": "Build job not found"})
        await websocket.close()
        return

    # Replay historical logs for reconnects / late joiners
    if job.log_text:
        await websocket.send_json({
            "type": "history",
            "lines": job.log_text.split("\n"),
        })

    if job.status in ("success", "failed"):
        msg_type = "complete" if job.status == "success" else "error"
        await websocket.send_json({
            "type": msg_type,
            "tool_id": str(job.tool_id),
            "message": job.error_msg or "",
        })
        await websocket.close()
        return

    r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    pubsub = r.pubsub()
    await pubsub.subscribe(f"build:{job_id}:logs")

    try:
        async for message in pubsub.listen():
            if message["type"] != "message":
                continue
            data = json.loads(message["data"])
            await websocket.send_json(data)
            if data.get("type") in ("complete", "error"):
                break
    except WebSocketDisconnect:
        pass
    finally:
        await pubsub.unsubscribe(f"build:{job_id}:logs")
        await r.aclose()
