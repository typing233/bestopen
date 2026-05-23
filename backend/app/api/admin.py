import secrets
import string
import uuid
from datetime import datetime, timedelta

import docker
import docker.errors
import httpx
import redis as sync_redis
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, func as sa_func

from app.database import get_db
from app.models import Tool, Session, BuildJob
from app.models.user import User, InviteCode
from app.schemas.auth import AdminSetupRequest, InviteCodeCreate, InviteCodeInfo, UserInfo
from app.schemas.tool import ToolDetail
from app.core.security import hash_password, require_admin
from app.utils.docker_client import get_docker_client
from app.config import settings

router = APIRouter()


def _generate_code() -> str:
    """Generate a human-readable 12-character code like ABCD-EFGH-1234."""
    pool = string.ascii_uppercase + string.digits
    raw = "".join(secrets.choice(pool) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:12]}"


async def _delete_registry_image(image_name: str, image_tag: str) -> None:
    """Delete an image manifest from the local registry (best-effort)."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"http://registry:5000/v2/{image_name}/manifests/{image_tag}",
                headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"},
            )
            if resp.status_code != 200:
                return
            digest = resp.headers.get("Docker-Content-Digest")
            if not digest:
                return
            await client.delete(
                f"http://registry:5000/v2/{image_name}/manifests/{digest}",
            )
    except Exception:
        pass  # best-effort; DB deletion proceeds regardless


@router.post("/setup", response_model=UserInfo, status_code=201)
async def admin_setup(req: AdminSetupRequest, db: AsyncSession = Depends(get_db)):
    """
    One-time endpoint to create the first admin account.
    Returns 409 if an admin already exists.

    Usage:
        curl -X POST /api/admin/setup \\
          -H 'Content-Type: application/json' \\
          -d '{"email":"you@example.com","password":"strong-password"}'
    """
    existing_admin = await db.execute(select(User).where(User.is_admin == True))  # noqa: E712
    if existing_admin.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Admin already exists. Use /api/auth/login.")

    admin = User(
        username=req.username,
        email=req.email,
        password_hash=hash_password(req.password),
        is_admin=True,
    )
    db.add(admin)
    await db.commit()
    return UserInfo(id=str(admin.id), username=admin.username, email=admin.email, is_admin=True)


@router.post("/invite-codes", response_model=InviteCodeInfo)
async def create_invite_code(
    req: InviteCodeCreate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Generate a new single-use invite code. Admin only."""
    code = InviteCode(
        code=_generate_code(),
        note=req.note,
        created_by_id=admin.id,
    )
    db.add(code)
    await db.commit()
    return InviteCodeInfo(
        id=str(code.id),
        code=code.code,
        note=code.note,
        used_by_id=str(code.used_by_id) if code.used_by_id else None,
        used_at=code.used_at,
        created_at=code.created_at,
    )


@router.get("/invite-codes")
async def list_invite_codes(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """List all invite codes. Admin only."""
    result = await db.execute(select(InviteCode).order_by(InviteCode.created_at.desc()))
    codes = result.scalars().all()
    return [
        InviteCodeInfo(
            id=str(c.id),
            code=c.code,
            note=c.note,
            used_by_id=str(c.used_by_id) if c.used_by_id else None,
            used_at=c.used_at,
            created_at=c.created_at,
        )
        for c in codes
    ]


@router.get("/tools", response_model=list[ToolDetail])
async def list_all_tools(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """List all tools regardless of status. Admin only."""
    result = await db.execute(select(Tool).order_by(Tool.created_at.desc()))
    return result.scalars().all()


@router.delete("/tools/{tool_id}", status_code=204)
async def delete_tool(
    tool_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """
    Delete a tool and all associated resources. Admin only.
    - Rejects deletion if the tool is currently being built.
    - Stops and removes all running session containers.
    - Deletes the image from the local registry.
    - Removes all DB records (sessions, build jobs, tool).
    After deletion the same GitHub URL can be re-submitted for a fresh build.
    """
    result = await db.execute(select(Tool).where(Tool.id == tool_id))
    tool = result.scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    if tool.status == "building":
        raise HTTPException(
            status_code=409,
            detail="该工具正在构建中，请等待构建完成后再删除",
        )

    # Stop and remove running session containers
    sessions_result = await db.execute(
        select(Session).where(
            Session.tool_id == tool_id,
            Session.status.in_(["starting", "running"]),
        )
    )
    active_sessions = sessions_result.scalars().all()
    if active_sessions:
        docker_client = get_docker_client()
        for session in active_sessions:
            if session.container_id:
                try:
                    c = docker_client.containers.get(session.container_id)
                    c.stop(timeout=5)
                    c.remove(force=True)
                except docker.errors.NotFound:
                    pass

    # Delete registry image
    if tool.image_name and tool.image_tag:
        await _delete_registry_image(tool.image_name, tool.image_tag)

    # Delete child records then the tool itself
    await db.execute(delete(Session).where(Session.tool_id == tool_id))
    await db.execute(delete(BuildJob).where(BuildJob.tool_id == tool_id))
    await db.delete(tool)
    await db.commit()


@router.get("/stats/containers")
async def get_container_stats(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Real-time container count and resource usage."""
    client = get_docker_client()

    # Count session containers
    containers = client.containers.list(filters={"label": "oss-platform.session"})
    total_mem_usage = 0
    total_cpu_percent = 0.0
    container_details = []

    for c in containers:
        try:
            stats = c.stats(stream=False)
            mem_usage = stats.get("memory_stats", {}).get("usage", 0)
            mem_limit = stats.get("memory_stats", {}).get("limit", 1)
            cpu_delta = stats.get("cpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0) - \
                        stats.get("precpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0)
            system_delta = stats.get("cpu_stats", {}).get("system_cpu_usage", 0) - \
                           stats.get("precpu_stats", {}).get("system_cpu_usage", 0)
            cpu_percent = (cpu_delta / system_delta * 100.0) if system_delta > 0 else 0.0

            total_mem_usage += mem_usage
            total_cpu_percent += cpu_percent
            container_details.append({
                "id": c.short_id,
                "name": c.name,
                "status": c.status,
                "health": c.attrs.get("State", {}).get("Health", {}).get("Status", "none"),
                "mem_mb": round(mem_usage / 1024 / 1024, 1),
                "cpu_percent": round(cpu_percent, 1),
            })
        except Exception:
            container_details.append({
                "id": c.short_id,
                "name": c.name,
                "status": c.status,
                "health": "unknown",
                "mem_mb": 0,
                "cpu_percent": 0,
            })

    # DB counts
    running_count = await db.scalar(
        select(sa_func.count()).select_from(Session).where(Session.status == "running")
    )

    return {
        "running_containers": len(containers),
        "db_running_sessions": running_count or 0,
        "total_mem_mb": round(total_mem_usage / 1024 / 1024, 1),
        "total_cpu_percent": round(total_cpu_percent, 1),
        "containers": container_details,
    }


@router.get("/stats/builds")
async def get_build_stats(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Build success rate statistics."""
    # Total builds
    total = await db.scalar(select(sa_func.count()).select_from(BuildJob)) or 0
    success = await db.scalar(
        select(sa_func.count()).select_from(BuildJob).where(BuildJob.status == "success")
    ) or 0
    failed = await db.scalar(
        select(sa_func.count()).select_from(BuildJob).where(BuildJob.status == "failed")
    ) or 0
    running = await db.scalar(
        select(sa_func.count()).select_from(BuildJob).where(BuildJob.status == "running")
    ) or 0
    pending = await db.scalar(
        select(sa_func.count()).select_from(BuildJob).where(BuildJob.status == "pending")
    ) or 0

    # Last 7 days daily breakdown
    seven_days_ago = datetime.utcnow() - timedelta(days=7)
    recent_jobs = await db.execute(
        select(BuildJob).where(BuildJob.created_at >= seven_days_ago).order_by(BuildJob.created_at)
    )
    daily_stats: dict = {}
    for job in recent_jobs.scalars().all():
        day = job.created_at.strftime("%m-%d")
        if day not in daily_stats:
            daily_stats[day] = {"success": 0, "failed": 0, "total": 0}
        daily_stats[day]["total"] += 1
        if job.status == "success":
            daily_stats[day]["success"] += 1
        elif job.status == "failed":
            daily_stats[day]["failed"] += 1

    return {
        "total": total,
        "success": success,
        "failed": failed,
        "running": running,
        "pending": pending,
        "success_rate": round(success / total * 100, 1) if total > 0 else 0,
        "daily": daily_stats,
    }


@router.get("/stats/popular-tools")
async def get_popular_tools(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Popular tools ranking by usage count."""
    result = await db.execute(
        select(Tool)
        .where(Tool.status == "ready")
        .order_by(Tool.usage_count.desc())
        .limit(20)
    )
    tools = result.scalars().all()
    return [
        {
            "id": str(t.id),
            "name": t.name,
            "category": t.category,
            "usage_count": t.usage_count or 0,
            "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
            "deploy_strategy": t.deploy_strategy,
        }
        for t in tools
    ]


@router.get("/stats/queue")
async def get_queue_stats(
    admin: User = Depends(require_admin),
):
    """Hermes task queue status from Redis/Celery."""
    try:
        r = sync_redis.from_url(settings.CELERY_BROKER_URL, decode_responses=True)
        # Celery stores tasks in Redis lists named after queues
        build_queue_len = r.llen("build") or 0
        default_queue_len = r.llen("default") or 0

        # Active workers info via Celery inspect
        from app.tasks.celery_app import celery_app
        inspect = celery_app.control.inspect(timeout=3.0)
        active = inspect.active() or {}
        reserved = inspect.reserved() or {}

        active_tasks = []
        for worker, tasks in active.items():
            for task in tasks:
                active_tasks.append({
                    "worker": worker,
                    "task": task.get("name", "").split(".")[-1],
                    "id": task.get("id", ""),
                    "started": task.get("time_start"),
                })

        total_reserved = sum(len(tasks) for tasks in reserved.values())

        r.close()
        return {
            "build_queue_pending": build_queue_len,
            "default_queue_pending": default_queue_len,
            "active_tasks": active_tasks,
            "reserved_tasks": total_reserved,
            "workers_online": len(active),
        }
    except Exception as e:
        return {
            "build_queue_pending": 0,
            "default_queue_pending": 0,
            "active_tasks": [],
            "reserved_tasks": 0,
            "workers_online": 0,
            "error": str(e),
        }


@router.get("/stats/health-monitor")
async def get_health_monitor_stats(
    admin: User = Depends(require_admin),
):
    """Latest container health monitor results from the 60s heartbeat task."""
    try:
        r = sync_redis.from_url(settings.REDIS_URL, decode_responses=True)
        data = r.hgetall("platform:health")
        r.close()
        if not data:
            return {"status": "no_data", "message": "Health monitor has not run yet"}
        return {
            "last_check": data.get("last_check"),
            "healthy": int(data.get("healthy", 0)),
            "unhealthy": int(data.get("unhealthy", 0)),
            "restarted": int(data.get("restarted", 0)),
            "expired": int(data.get("expired", 0)),
            "oom_killed": int(data.get("oom_killed", 0)),
            "high_memory": int(data.get("high_memory", 0)),
            "total_sessions": int(data.get("total_sessions", 0)),
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}
