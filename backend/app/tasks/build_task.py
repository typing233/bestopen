import json
from datetime import datetime

import httpx
from sqlalchemy import text

from app.tasks.celery_app import celery_app
from app.database import SyncSessionLocal
from app.models import Session
from app.utils.docker_client import get_docker_client
from app.config import settings
import docker
import docker.errors


def _update_job(db, job_id: str, **kwargs):
    db.execute(
        text("UPDATE build_jobs SET " + ", ".join(f"{k} = :{k}" for k in kwargs) + " WHERE id = :id"),
        {**kwargs, "id": job_id},
    )
    db.commit()


def _update_tool(db, tool_id: str, **kwargs):
    db.execute(
        text("UPDATE tools SET " + ", ".join(f"{k} = :{k}" for k in kwargs) + " WHERE id = :id"),
        {**kwargs, "id": tool_id},
    )
    db.commit()


def _image_exists_in_registry(image_name: str, image_tag: str) -> bool:
    """Check the local registry for the image. Uses registry:5000 (Docker internal DNS)."""
    try:
        resp = httpx.get(
            f"http://registry:5000/v2/{image_name}/tags/list",
            timeout=10.0,
        )
        if resp.status_code == 200:
            tags = resp.json().get("tags") or []
            return image_tag in tags
    except Exception:
        pass
    return False


@celery_app.task(bind=True, name="app.tasks.build_task.build_pipeline_task", queue="build")
def build_pipeline_task(self, job_id: str, tool_id: str, github_url: str):
    from app.agent.build_agent import run_build_agent

    db = SyncSessionLocal()
    try:
        _update_job(db, job_id, status="running", started_at=datetime.utcnow())
        _update_tool(db, tool_id, status="building")

        # Delegate the entire pipeline to the Hermes agent
        result = run_build_agent(job_id=job_id, tool_id=tool_id, github_url=github_url)

        if result.get("project_type") == "unsupported":
            reason = result.get("description", "该仓库不支持自动部署")
            _update_job(db, job_id, status="failed", error_msg=reason, finished_at=datetime.utcnow())
            _update_tool(db, tool_id, status="failed", failure_reason=reason)
            _publish_final(job_id, "error", tool_id=tool_id, message=reason)
            return

        image_name = result.get("image_name", "")
        image_tag = result.get("image_tag", "")

        if not image_name or not image_tag or not _image_exists_in_registry(image_name, image_tag):
            reason = "构建未产生有效镜像（智能体未完成构建或镜像未推送到仓库）"
            _update_job(db, job_id, status="failed", error_msg=reason, finished_at=datetime.utcnow())
            _update_tool(db, tool_id, status="failed", failure_reason=reason)
            _publish_final(job_id, "error", tool_id=tool_id, message=reason)
            return

        _update_tool(
            db, tool_id,
            status="ready",
            image_name=image_name,
            image_tag=image_tag,
            project_type=result.get("project_type"),
            deploy_strategy=result.get("deploy_strategy"),
            description=result.get("description"),
            name=result.get("name", github_url.split("/")[-1]),
            category=result.get("category"),
            required_configs=json.dumps(result.get("required_configs", [])),
            suggested_commands=json.dumps(result.get("suggested_commands", {})),
            quickstart_md=result.get("quickstart_md"),
            built_at=datetime.utcnow(),
        )
        _update_job(db, job_id, status="success", finished_at=datetime.utcnow())
        _publish_final(job_id, "complete", tool_id=tool_id)

    except Exception as exc:
        err = str(exc)
        _update_job(db, job_id, status="failed", error_msg=err, finished_at=datetime.utcnow())
        _update_tool(db, tool_id, status="failed", failure_reason=err)
        _publish_final(job_id, "error", tool_id=tool_id, message=err)
        raise
    finally:
        db.close()


def _publish_final(job_id: str, msg_type: str, **kwargs):
    import redis as sync_redis
    r = sync_redis.from_url(settings.REDIS_URL, decode_responses=True)
    r.publish(f"build:{job_id}:logs", json.dumps({"type": msg_type, **kwargs}))
    r.close()


@celery_app.task(name="app.tasks.build_task.cleanup_expired_sessions")
def cleanup_expired_sessions():
    db = SyncSessionLocal()
    client = get_docker_client()
    now = datetime.utcnow()

    try:
        expired = db.query(Session).filter(
            Session.status == "running",
            Session.expires_at < now,
        ).all()

        for session in expired:
            if session.container_id:
                try:
                    c = client.containers.get(session.container_id)
                    c.stop(timeout=5)
                    c.remove(force=True)
                except docker.errors.NotFound:
                    pass
                except docker.errors.APIError:
                    pass
            session.status = "expired"
            session.destroyed_at = now

        db.commit()

        # Also clean up orphaned containers (containers with our label but no matching DB session)
        _cleanup_orphaned_containers(client, db)
    finally:
        db.close()


def _cleanup_orphaned_containers(client, db):
    """Remove containers labeled as session containers that have no matching running DB session."""
    import logging
    logger = logging.getLogger(__name__)
    try:
        containers = client.containers.list(
            all=True, filters={"label": "oss-platform.session"}
        )
        for c in containers:
            session_id = c.labels.get("oss-platform.session", "")
            if not session_id:
                continue
            session = db.query(Session).filter(Session.id == session_id).first()
            if session is None or session.status not in ("running", "starting"):
                logger.info(f"Removing orphaned container {c.short_id} (session={session_id})")
                try:
                    c.stop(timeout=5)
                    c.remove(force=True)
                except docker.errors.NotFound:
                    pass
                except docker.errors.APIError:
                    pass
    except Exception as e:
        logger.warning(f"Orphan cleanup error: {e}")


@celery_app.task(name="app.tasks.build_task.monitor_container_health")
def monitor_container_health():
    """Check health of running session containers every 60s, restart unhealthy ones.

    - Restarts containers that are unhealthy or exited/dead.
    - Detects OOM-killed containers and marks them immediately expired.
    - Detects memory pressure (>90% usage) and logs warnings.
    - Tracks consecutive failures per container via Redis to avoid infinite loops.
    - Marks sessions as expired when container is gone or max restarts exceeded.
    - Records health events in Redis for admin dashboard visibility.
    """
    import logging
    import redis as sync_redis_mod
    logger = logging.getLogger(__name__)

    db = SyncSessionLocal()
    client = get_docker_client()

    try:
        running_sessions = db.query(Session).filter(
            Session.status == "running",
        ).all()

        healthy_count = 0
        unhealthy_count = 0
        restarted_count = 0
        expired_count = 0
        oom_killed_count = 0
        high_memory_count = 0

        r = None
        try:
            r = sync_redis_mod.from_url(settings.REDIS_URL, decode_responses=True)
        except Exception:
            pass

        for session in running_sessions:
            if not session.container_id:
                continue
            try:
                c = client.containers.get(session.container_id)
                state = c.attrs.get("State", {})
                health = state.get("Health", {})
                health_status = health.get("Status", "none")
                restart_count = c.attrs.get("RestartCount", 0)
                oom_killed = state.get("OOMKilled", False)

                if oom_killed:
                    logger.warning(
                        f"Container {c.short_id} was OOM-killed, "
                        f"marking session {session.id} as expired"
                    )
                    try:
                        c.stop(timeout=5)
                        c.remove(force=True)
                    except Exception:
                        pass
                    session.status = "expired"
                    session.destroyed_at = datetime.utcnow()
                    oom_killed_count += 1
                    expired_count += 1
                    continue

                # Memory pressure detection
                try:
                    stats = c.stats(stream=False)
                    mem_usage = stats.get("memory_stats", {}).get("usage", 0)
                    mem_limit = stats.get("memory_stats", {}).get("limit", 1)
                    if mem_limit > 0 and mem_usage / mem_limit > 0.9:
                        high_memory_count += 1
                        logger.warning(
                            f"Container {c.short_id} memory pressure: "
                            f"{mem_usage // 1024 // 1024}MB / {mem_limit // 1024 // 1024}MB "
                            f"({mem_usage * 100 // mem_limit}%)"
                        )
                except Exception:
                    pass

                if health_status == "healthy" or (health_status == "none" and c.status == "running"):
                    healthy_count += 1
                    # Clear consecutive failure counter on healthy state
                    if r:
                        r.delete(f"container:failures:{session.container_id}")
                    continue

                if health_status == "starting" and c.status == "running":
                    healthy_count += 1
                    continue

                unhealthy_count += 1

                # Track consecutive failures in Redis
                consecutive_failures = 0
                if r:
                    consecutive_failures = int(r.incr(f"container:failures:{session.container_id}"))
                    r.expire(f"container:failures:{session.container_id}", 600)

                if health_status == "unhealthy" or c.status in ("exited", "dead"):
                    if restart_count >= 3 or consecutive_failures >= 5:
                        logger.warning(
                            f"Container {c.short_id} exceeded max restarts "
                            f"(docker_restarts={restart_count}, consecutive_failures={consecutive_failures}), "
                            f"marking session {session.id} as expired"
                        )
                        try:
                            c.stop(timeout=5)
                            c.remove(force=True)
                        except Exception:
                            pass
                        session.status = "expired"
                        session.destroyed_at = datetime.utcnow()
                        expired_count += 1
                        if r:
                            r.delete(f"container:failures:{session.container_id}")
                    else:
                        logger.info(
                            f"Restarting container {c.short_id} "
                            f"(health={health_status}, status={c.status}, "
                            f"restarts={restart_count}, failures={consecutive_failures})"
                        )
                        c.restart(timeout=10)
                        restarted_count += 1

            except docker.errors.NotFound:
                session.status = "expired"
                session.destroyed_at = datetime.utcnow()
                expired_count += 1
            except docker.errors.APIError as e:
                logger.warning(f"Docker API error for session {session.id}: {e}")

        db.commit()

        # Publish health summary to Redis for admin dashboard
        if r:
            try:
                r.hset("platform:health", mapping={
                    "last_check": datetime.utcnow().isoformat(),
                    "healthy": str(healthy_count),
                    "unhealthy": str(unhealthy_count),
                    "restarted": str(restarted_count),
                    "expired": str(expired_count),
                    "oom_killed": str(oom_killed_count),
                    "high_memory": str(high_memory_count),
                    "total_sessions": str(len(running_sessions)),
                })
                r.expire("platform:health", 300)
            except Exception:
                pass

        if r:
            try:
                r.close()
            except Exception:
                pass

    finally:
        db.close()


@celery_app.task(name="app.tasks.build_task.cleanup_stale_repos")
def cleanup_stale_repos():
    """Clean up old repo clones from /tmp/repos that are no longer needed.

    Repos older than 2 hours with no active build job are removed to free disk space.
    """
    import os
    import shutil
    import logging
    logger = logging.getLogger(__name__)

    repo_base = "/tmp/repos"
    if not os.path.isdir(repo_base):
        return

    now = datetime.utcnow().timestamp()
    max_age = 2 * 3600  # 2 hours

    db = SyncSessionLocal()
    try:
        for entry in os.listdir(repo_base):
            path = os.path.join(repo_base, entry)
            if not os.path.isdir(path):
                continue
            try:
                mtime = os.path.getmtime(path)
                if now - mtime < max_age:
                    continue
                from app.models import BuildJob
                active = db.query(BuildJob).filter(
                    BuildJob.id == entry,
                    BuildJob.status.in_(["pending", "running"]),
                ).first()
                if active:
                    continue
                shutil.rmtree(path, ignore_errors=True)
                logger.info(f"Cleaned stale repo: {entry}")
            except Exception as e:
                logger.warning(f"Error cleaning repo {entry}: {e}")
    finally:
        db.close()
