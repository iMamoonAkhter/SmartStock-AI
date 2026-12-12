"""Dedicated, bounded ML queue. API startup never connects to the broker."""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()
celery_app = Celery("smartstock", broker=settings.redis_url.get_secret_value(), include=["app.workers.ml_tasks", "app.workers.release_tasks"])
celery_app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    task_ignore_result=True,
    task_default_queue="smartstock_ml",
    task_routes={"smartstock.ml.train_model": {"queue": "smartstock_ml"}, "smartstock.ml.release_model": {"queue": "smartstock_ml"}},
    task_publish_retry=False,
    broker_connection_timeout=3,
    broker_transport_options={
        "socket_connect_timeout": 3,
        "socket_timeout": 3,
        "retry_on_timeout": False,
        "visibility_timeout": settings.ml_job_timeout_seconds + 300,
    },
    worker_prefetch_multiplier=1,
    worker_concurrency=1,
    worker_enable_remote_control=False,
)
