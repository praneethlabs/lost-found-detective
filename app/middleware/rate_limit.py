"""In-memory sliding-window rate limiter middleware."""

import time
from collections import defaultdict, deque
from typing import Awaitable, Callable, Deque, Dict

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.constants import RATE_LIMIT_EXCEEDED_MSG


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Basic per-IP sliding-window rate limiter protecting write and API endpoints."""

    def __init__(self, app: object, max_requests: int = 120, window_seconds: int = 60) -> None:
        """Configure per-IP sliding-window rate limits."""
        super().__init__(app)  # type: ignore[arg-type]
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Reject requests exceeding max_requests within the rolling window."""
        if request.url.path.startswith("/static") or request.url.path == "/health":
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        bucket = self._buckets[client_ip]

        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            return JSONResponse(
                status_code=429,
                content={"detail": RATE_LIMIT_EXCEEDED_MSG},
                headers={"Retry-After": str(self.window_seconds)},
            )

        bucket.append(now)
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(self.max_requests)
        response.headers["X-RateLimit-Remaining"] = str(max(0, self.max_requests - len(bucket)))
        return response
