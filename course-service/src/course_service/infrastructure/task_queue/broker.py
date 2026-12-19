from taskiq import TaskiqScheduler
from taskiq.middlewares import SmartRetryMiddleware
from taskiq.schedule_sources import LabelScheduleSource
from taskiq_redis import RedisStreamBroker

from course_service.core.config import get_settings

settings = get_settings()

broker = RedisStreamBroker(
    url=settings.redis_url,
    queue_name="course_service",
)

broker.with_middlewares(
    SmartRetryMiddleware(
        default_retry_count=3,
        default_delay=5,
        use_jitter=True,
        use_delay_exponent=True,
        max_delay_exponent=60,
    )
)

scheduler = TaskiqScheduler(
    broker=broker,
    sources=[LabelScheduleSource(broker)],
)
