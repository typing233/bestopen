from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery(
    "oss_platform",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.tasks.build_task"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_max_tasks_per_child=50,
    worker_max_memory_per_child=512_000,  # 512MB - recycle workers that leak memory
    task_soft_time_limit=900,  # 15 min soft limit for build tasks
    task_time_limit=1200,  # 20 min hard limit
    broker_connection_retry_on_startup=True,
    broker_pool_limit=20,
    redis_max_connections=40,
    result_expires=3600,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    broker_transport_options={
        "visibility_timeout": 1800,
        "socket_keepalive": True,
        "retry_on_timeout": True,
        "socket_connect_timeout": 10,
        "socket_timeout": 30,
    },
    task_routes={
        "app.tasks.build_task.build_pipeline_task": {"queue": "build"},
        "app.tasks.build_task.cleanup_expired_sessions": {"queue": "default"},
        "app.tasks.build_task.monitor_container_health": {"queue": "default"},
        "app.tasks.build_task.cleanup_stale_repos": {"queue": "default"},
    },
    beat_schedule={
        "cleanup-expired-sessions": {
            "task": "app.tasks.build_task.cleanup_expired_sessions",
            "schedule": crontab(minute="*/2"),
        },
        "monitor-container-health": {
            "task": "app.tasks.build_task.monitor_container_health",
            "schedule": 60.0,  # every 60 seconds
        },
        "cleanup-stale-build-repos": {
            "task": "app.tasks.build_task.cleanup_stale_repos",
            "schedule": crontab(minute="*/30"),
        },
    },
)
