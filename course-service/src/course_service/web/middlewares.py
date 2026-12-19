import logging
import time
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from fastapi import Request, Response
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"


async def correlation_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = request.headers.get(REQUEST_ID_HEADER)

    try:
        UUID(request_id) if request_id else None
    except ValueError:
        request_id = None

    request_id = request_id or str(uuid4())
    request.state.request_id = request_id

    response = await call_next(request)

    response.headers[REQUEST_ID_HEADER] = request_id
    return response


async def rate_limit_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    settings = request.app.state.settings
    limiter = request.app.state.rate_limiter

    client_ip = request.client.host if request.client else "unknown"

    now = int(time.time())
    window = settings.rate_limit_window_seconds
    window_number = now // window
    retry_after = window - now % window

    key = f"rate_limit:{client_ip}:{window_number}"

    try:
        count = await limiter.increment(key, window)
    except Exception:
        logger.exception("Rate limiter Redis request failed")
        return await call_next(request)

    if count > settings.rate_limit_requests:
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests"},
            headers={"Retry-After": str(retry_after)},
        )

    return await call_next(request)
