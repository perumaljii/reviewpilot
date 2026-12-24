
from celery import Celery

from app.core.config import settings


celery_app = Celery(
    "reviewpilot",
    broker=settings.CELERY_BROKER_URL,
    include=[
        "app.workers.tasks.webhook_tasks",
    ],
)

celery_app.conf.update(
    # Serialization
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",

    # Timezone
    timezone="UTC",
    enable_utc=True,

    # Task execution
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,

    # Redis broker
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "visibility_timeout": 3600,
    },

    # Queue
    task_default_queue="reviewpilot",
)
