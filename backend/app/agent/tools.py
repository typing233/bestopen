"""
Minimal custom Hermes plugin for the OSS build platform.

All build operations (git clone, file read/write, docker build/push/verify)
are handled by Hermes built-in tools:
  - terminal   → git clone, docker build, docker push, docker run, curl
  - read_file  → inspect README, requirements.txt, package.json
  - write_file → write Dockerfile, QUICKSTART.md (project guide)
  - search_files → grep for API key patterns

We only register ONE custom tool that Hermes cannot provide:
  - publish_step: publish pipeline progress events to Redis for WebSocket streaming
"""

import contextvars
import json
import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

# Per-task context — safe across concurrent Celery workers via contextvars
_job_id: contextvars.ContextVar[str] = contextvars.ContextVar("job_id", default="")
_redis_client: contextvars.ContextVar[Any] = contextvars.ContextVar("redis_client", default=None)
# Accumulates log lines in memory; flushed to build_jobs.log_text periodically
_log_lines: contextvars.ContextVar[list] = contextvars.ContextVar("log_lines", default=None)


def _flush_logs_to_db() -> None:
    """Write all buffered log lines to build_jobs.log_text (full replace, not append)."""
    lines = _log_lines.get(None)
    job_id = _job_id.get("")
    if not lines or not job_id:
        return
    log_text = "\n".join(lines)
    try:
        from app.database import SyncSessionLocal
        from sqlalchemy import text as sqlt
        db = SyncSessionLocal()
        try:
            db.execute(sqlt("UPDATE build_jobs SET log_text = :t WHERE id = :id"), {"t": log_text, "id": job_id})
            db.commit()
        finally:
            db.close()
    except Exception:
        pass


def _publish_step(step: str) -> None:
    job_id = _job_id.get("")
    r = _redis_client.get(None)
    if not job_id or r is None:
        return
    payload = json.dumps({"type": "step", "step": step, "ts": datetime.utcnow().isoformat()})
    try:
        r.publish(f"build:{job_id}:logs", payload)
    except Exception:
        pass


def _log(message: str, level: str = "info") -> None:
    job_id = _job_id.get("")
    r = _redis_client.get(None)
    payload = json.dumps({
        "type": "log", "level": level,
        "message": message, "ts": datetime.utcnow().isoformat(),
    })
    if job_id and r is not None:
        try:
            r.publish(f"build:{job_id}:logs", payload)
        except Exception:
            pass

    # Accumulate for DB persistence
    lines = _log_lines.get(None)
    if lines is not None:
        lines.append(message)
        # Flush every 40 lines to avoid huge gap if the build dies mid-way
        if len(lines) % 40 == 0:
            _flush_logs_to_db()

    logger.info("[%s] %s", job_id[:8] if job_id else "??", message)


def _handle_publish_step(args: dict, **kwargs) -> str:
    step = args.get("step", "")
    message = args.get("message", "")
    _publish_step(step)
    if message:
        _log(message)

    # Update current_step in DB and flush accumulated logs so the my-builds
    # polling endpoint always reflects real progress.
    job_id = _job_id.get("")
    if job_id:
        try:
            from app.database import SyncSessionLocal
            from sqlalchemy import text as sqlt
            lines = _log_lines.get(None)
            log_text = "\n".join(lines) if lines else None
            db = SyncSessionLocal()
            try:
                if log_text is not None:
                    db.execute(
                        sqlt("UPDATE build_jobs SET current_step = :s, log_text = :t WHERE id = :id"),
                        {"s": step, "t": log_text, "id": job_id},
                    )
                else:
                    db.execute(
                        sqlt("UPDATE build_jobs SET current_step = :s WHERE id = :id"),
                        {"s": step, "id": job_id},
                    )
                db.commit()
            finally:
                db.close()
        except Exception:
            pass

    return json.dumps({"ok": True, "step": step})


_PUBLISH_STEP_SCHEMA = {
    "name": "publish_step",
    "description": (
        "Publish a build pipeline progress event to the frontend WebSocket stream. "
        "Call this at the start of each major phase so the UI progress bar stays in sync."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "step": {
                "type": "string",
                "description": "Pipeline phase identifier",
                "enum": [
                    "clone_and_analyze",
                    "detect_requirements",
                    "generate_dockerfile",
                    "generate_guide",
                    "build_and_verify",
                    "build_retry",
                ],
            },
            "message": {
                "type": "string",
                "description": "Optional log message shown to the user",
            },
        },
        "required": ["step"],
    },
}


_registered = False


def register_build_tools() -> None:
    """
    Register the OSS platform's custom tool with the Hermes registry.
    Idempotent — safe to call multiple times.
    """
    global _registered
    if _registered:
        return

    from tools.registry import registry

    registry.register(
        name="publish_step",
        toolset="oss_build",
        schema=_PUBLISH_STEP_SCHEMA,
        handler=_handle_publish_step,
        override=True,
        description="Publish build pipeline progress to WebSocket",
        emoji="📡",
    )

    # Make 'oss_build' a resolvable toolset name so it works with enabled_toolsets
    try:
        import toolsets as _ts
        toolsets_dict = getattr(_ts, "_TOOLSETS", None) or getattr(_ts, "TOOLSETS", None)
        if isinstance(toolsets_dict, dict) and "oss_build" not in toolsets_dict:
            toolsets_dict["oss_build"] = {
                "description": "OSS Platform — build pipeline progress events",
                "tools": ["publish_step"],
            }
    except Exception:
        pass  # Fails gracefully; tool is still registered and will appear in "all tools"

    _registered = True
    logger.info("OSS build_pipeline tool registered (publish_step only — all other tools use Hermes built-ins)")
