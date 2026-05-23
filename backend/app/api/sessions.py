import uuid
import random
import socket
import logging
import threading
import asyncio
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func as sa_func
import docker
import docker.errors
import docker.types

from app.database import get_db
from app.models import Tool, Session
from app.models.user import User
from app.schemas import SessionCreate, SessionStatus, SessionCreateResponse
from app.config import settings
from app.utils.docker_client import get_docker_client
from app.core.security import get_current_user

router = APIRouter()

logger = logging.getLogger(__name__)

SESSION_DURATION_MINUTES = 30
MAX_RENEWALS = 3
MAX_CONCURRENT_SESSIONS = 80
MAX_SESSIONS_PER_USER = 3

# Port range for session containers on host
SESSION_PORT_MIN = 40000
SESSION_PORT_MAX = 49999

# Semaphore to limit concurrent container creation (prevent Docker daemon overload)
_create_lock = threading.Lock()
_create_semaphore = asyncio.Semaphore(5)

CONTAINER_PORT_MAP = {
    "streamlit": 8501,
    "gradio": 7860,
    "fastapi": 8000,
    "flask": 5000,
    "nextjs": 3000,
    "express": 3000,
    "ttyd": 7681,
    "novnc": 6080,
    "direct": 8080,
    "python_lib": 7860,
}


def _detect_strategy_from_image(image_ref: str) -> str:
    """Infer deploy strategy from image env vars when deploy_strategy is not stored."""
    client = get_docker_client()
    try:
        img = client.images.get(image_ref)
        env = img.attrs.get("Config", {}).get("Env", [])
        env_keys = {e.split("=")[0] for e in (env or [])}
        if "GRADIO_SERVER_NAME" in env_keys:
            return "gradio"
        if "STREAMLIT_SERVER_PORT" in env_keys or any("STREAMLIT" in k for k in env_keys):
            return "streamlit"
    except Exception:
        pass
    return "direct"


def _get_container_port(image_ref: str, deploy_strategy: str | None) -> int:
    port = CONTAINER_PORT_MAP.get(deploy_strategy or "", 0)
    if port:
        return port
    client = get_docker_client()
    try:
        img = client.images.get(image_ref)
        exposed = img.attrs.get("Config", {}).get("ExposedPorts", {})
        if exposed:
            first_port = next(iter(exposed))
            return int(first_port.split("/")[0])
    except Exception:
        pass
    return 8080


def _find_free_port() -> int:
    for _ in range(50):
        port = random.randint(SESSION_PORT_MIN, SESSION_PORT_MAX)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("localhost", port)) != 0:
                return port
    raise RuntimeError("No free port found in session range")


@router.post("", response_model=SessionCreateResponse)
async def create_session(req: SessionCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Tool).where(Tool.id == req.tool_id))
    tool = result.scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    if tool.status != "ready":
        raise HTTPException(status_code=400, detail=f"Tool is not ready (status: {tool.status})")

    # Concurrency guard: limit total running sessions to prevent resource exhaustion
    active_count = await db.scalar(
        select(sa_func.count()).select_from(Session).where(Session.status == "running")
    )
    if active_count and active_count >= MAX_CONCURRENT_SESSIONS:
        raise HTTPException(status_code=503, detail="服务器繁忙，当前运行会话已达上限，请稍后再试")

    # Per-user limit: prevent a single user from monopolizing resources
    user_sessions = await db.scalar(
        select(sa_func.count()).select_from(Session).where(
            Session.status == "running",
            Session.user_id == current_user.id,
        )
    )
    if user_sessions and user_sessions >= MAX_SESSIONS_PER_USER:
        raise HTTPException(status_code=429, detail=f"每位用户最多同时运行 {MAX_SESSIONS_PER_USER} 个会话，请先关闭已有会话")

    session_id = uuid.uuid4()
    image_ref = f"localhost:5000/{tool.image_name}:{tool.image_tag}"
    container_port = _get_container_port(image_ref, tool.deploy_strategy)

    # Route through Nginx proxy so the browser only needs port 80
    proxy_path = f"/api/session-proxy/{session_id}"
    domain = settings.DOMAIN
    if domain == "localhost":
        access_url = f"http://localhost{proxy_path}/"
    else:
        access_url = f"http://{domain}{proxy_path}/"

    expires_at = datetime.utcnow() + timedelta(minutes=SESSION_DURATION_MINUTES)

    # Tell the app framework its public base path so it generates correct URLs
    BASE_URL_PATH_ENVS = {
        "streamlit": "STREAMLIT_SERVER_BASE_URL_PATH",
        "gradio": "GRADIO_ROOT_PATH",
    }
    env_vars = dict(req.configs)
    strategy = tool.deploy_strategy or _detect_strategy_from_image(image_ref)
    if strategy in BASE_URL_PATH_ENVS:
        env_vars[BASE_URL_PATH_ENVS[strategy]] = proxy_path
    # Force IPv4 binding for frameworks that may default to IPv6
    if strategy == "gradio" or strategy == "python_lib":
        env_vars.setdefault("GRADIO_SERVER_NAME", "0.0.0.0")
    elif strategy == "streamlit":
        env_vars.setdefault("STREAMLIT_SERVER_ADDRESS", "0.0.0.0")

    container_name = f"session-{session_id.hex}"
    client = get_docker_client()

    # Pull image to local Docker if only in registry (handles concurrent first-pull)
    try:
        client.images.get(image_ref)
    except docker.errors.ImageNotFound:
        try:
            client.images.pull(image_ref.rsplit(":", 1)[0], tag=image_ref.rsplit(":", 1)[1])
        except docker.errors.APIError:
            raise HTTPException(status_code=500, detail="Tool image not found in registry")

    # Create container with retry for transient Docker daemon errors.
    # Use semaphore to limit concurrent creations (prevent Docker daemon overload)
    # and a lock to prevent name collisions.
    async with _create_semaphore:
        container = None
        last_error = ""
        with _create_lock:
            for attempt in range(3):
                try:
                    container = client.containers.run(
                        image=image_ref,
                        name=container_name,
                        detach=True,
                        environment=env_vars,
                        mem_limit="2g",
                        memswap_limit="2g",
                        nano_cpus=1_500_000_000,  # 1.5 CPU cores
                        pids_limit=512,
                        tmpfs={
                            "/tmp": "rw,nosuid,size=512m",
                        },
                        read_only=False,
                        user="1000:1000",
                        security_opt=["no-new-privileges:true"],
                        cap_drop=["ALL"],
                        cap_add=["NET_BIND_SERVICE"],
                        sysctls={"net.ipv6.conf.all.disable_ipv6": "1"},
                        ulimits=[
                            docker.types.Ulimit(name="nofile", soft=65536, hard=65536),
                            docker.types.Ulimit(name="nproc", soft=4096, hard=4096),
                        ],
                        network="proxy",
                        restart_policy={"Name": "on-failure", "MaximumRetryCount": 3},
                        healthcheck={
                            "Test": ["CMD-SHELL", f"curl -sf http://localhost:{container_port}/ || wget -qO- http://localhost:{container_port}/ || exit 1"],
                            "Interval": 60_000_000_000,
                            "Timeout": 10_000_000_000,
                            "Retries": 3,
                            "StartPeriod": 60_000_000_000,
                        },
                        labels={
                            "oss-platform.session": str(session_id),
                            "oss-platform.tool": str(req.tool_id),
                            "oss-platform.port": str(container_port),
                            "oss-platform.strategy": strategy,
                            "oss-platform.created": datetime.utcnow().isoformat(),
                        },
                    )
                    break
                except docker.errors.ImageNotFound:
                    raise HTTPException(status_code=500, detail="Tool image not found in registry")
                except docker.errors.APIError as e:
                    last_error = str(e)
                    if attempt < 2 and ("conflict" in last_error.lower() or "already in use" in last_error.lower()):
                        try:
                            stale = client.containers.get(container_name)
                            stale.remove(force=True)
                        except Exception:
                            pass
                        continue
                    elif attempt < 2:
                        import time
                        time.sleep(0.3)
                        continue
                    raise HTTPException(status_code=500, detail=f"Failed to start container: {last_error}")

    session = Session(
        id=session_id,
        tool_id=req.tool_id,
        user_id=current_user.id,
        container_id=container.id,
        subdomain=str(container_port),  # store internal container port; proxy uses container name + this port
        access_url=access_url,
        status="running",
        expires_at=expires_at,
    )
    db.add(session)

    tool.usage_count = (tool.usage_count or 0) + 1
    tool.last_used_at = datetime.utcnow()
    await db.commit()

    return SessionCreateResponse(
        session_id=session_id,
        access_url=access_url,
        expires_at=expires_at,
    )


@router.get("/{session_id}/status", response_model=SessionStatus)
async def get_session_status(session_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Session).where(Session.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    seconds_remaining = None
    if session.expires_at and session.status == "running":
        delta = (session.expires_at - datetime.utcnow()).total_seconds()
        seconds_remaining = max(0, int(delta))

    return SessionStatus(
        id=session.id,
        tool_id=session.tool_id,
        access_url=session.access_url,
        status=session.status,
        expires_at=session.expires_at,
        seconds_remaining=seconds_remaining,
        renewal_count=session.renewal_count,
    )


@router.post("/{session_id}/renew")
async def renew_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Session).where(Session.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.status != "running":
        raise HTTPException(status_code=400, detail="Session is not running")
    if session.renewal_count >= MAX_RENEWALS:
        raise HTTPException(status_code=400, detail=f"Maximum renewals ({MAX_RENEWALS}) reached")

    session.expires_at = (session.expires_at or datetime.utcnow()) + timedelta(minutes=SESSION_DURATION_MINUTES)
    session.renewal_count += 1
    await db.commit()

    return {"expires_at": session.expires_at, "renewal_count": session.renewal_count}


@router.delete("/{session_id}")
async def destroy_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Session).where(Session.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    _stop_container(session.container_id)

    session.status = "destroyed"
    session.destroyed_at = datetime.utcnow()
    await db.commit()

    return {"status": "destroyed"}


def _stop_container(container_id: str | None) -> None:
    if not container_id:
        return
    client = get_docker_client()
    try:
        c = client.containers.get(container_id)
        c.stop(timeout=5)
        c.remove(force=True)
    except docker.errors.NotFound:
        pass
    except docker.errors.APIError as e:
        logger.warning(f"Failed to stop container {container_id}: {e}")
