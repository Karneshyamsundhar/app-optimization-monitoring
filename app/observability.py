"""Logging and metrics: what the app records about every request."""

import json
import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import uuid4

from prometheus_client import Counter, Gauge, Histogram
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)

REQUESTS = Histogram(
    "http_request_duration_seconds",
    "Time to answer a request",
    ["method", "route", "status"],
    buckets=BUCKETS,
)
IN_PROGRESS = Gauge("http_requests_in_progress", "Requests being handled now")
QUERIES = Histogram("db_query_duration_seconds", "Time per SQL query", buckets=BUCKETS)
CACHE = Counter("cache_requests_total", "Cache lookups", ["result"])  # hit, miss or error

access_log = logging.getLogger("app.access")


@dataclass
class RequestStats:
    """Filled in while a request runs."""

    request_id: str
    queries: int = 0
    db_seconds: float = 0.0


current: ContextVar[RequestStats | None] = ContextVar("request_stats", default=None)


def record_query(seconds: float) -> None:
    QUERIES.observe(seconds)
    if stats := current.get():
        stats.queries += 1
        stats.db_seconds += seconds


class ObservabilityMiddleware:
    """Gives each request an ID, measures it and writes one log line.

    It also adds a Server-Timing header, which browser developer tools display.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/metrics":
            await self.app(scope, receive, send)
            return

        given = Headers(scope=scope).get("x-request-id", "")
        # Accept only safe IDs, so a caller cannot inject text into the logs.
        request_id = given if re.fullmatch(r"[\w-]{1,64}", given) else uuid4().hex
        stats = RequestStats(request_id)
        token = current.set(stats)
        status = 500
        start = time.perf_counter()

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["Server-Timing"] = (
                    f'db;dur={stats.db_seconds * 1000:.1f};desc="{stats.queries} queries", '
                    f"total;dur={(time.perf_counter() - start) * 1000:.1f}"
                )
            await send(message)

        IN_PROGRESS.inc()
        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            seconds = time.perf_counter() - start
            IN_PROGRESS.dec()
            current.reset(token)
            # The route template, not the raw path: /customers/1 and /customers/2 are one series.
            route = getattr(scope.get("route"), "path", "unmatched")
            REQUESTS.labels(scope["method"], route, str(status)).observe(seconds)
            access_log.log(
                logging.ERROR if status >= 500 else logging.INFO,
                "request",
                extra={
                    "fields": {
                        "request_id": request_id,
                        "method": scope["method"],
                        "route": route,
                        "status": status,
                        "duration_ms": round(seconds * 1000, 1),
                        "db_queries": stats.queries,
                        "db_ms": round(stats.db_seconds * 1000, 1),
                    }
                },
            )


class JsonFormatter(logging.Formatter):
    """One JSON object per line, which log tools can search and filter."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if "request_id" not in entry and (stats := current.get()):
            entry["request_id"] = stats.request_id
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # Uvicorn's own access log would repeat ours.
    logging.getLogger("uvicorn.access").disabled = True
