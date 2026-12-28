"""HTTP API (the optimized version)."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg import OperationalError
from psycopg_pool import PoolTimeout

from app.cache import Cache
from app.config import Settings, get_settings
from app.database import Database
from app.observability import ObservabilityMiddleware, configure_logging
from app.schemas import Id, NewOrder, OrderFilter
from app.store import NotFoundError, OutOfStockError, Store

logger = logging.getLogger("app")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    database = Database(settings.database_url, settings.db_pool_size, settings.slow_query_ms)
    cache = Cache(settings.redis_url, settings.cache_ttl_seconds, settings.cache_enabled)
    store = Store(database, cache)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        database.open()
        yield
        database.close()
        cache.close()

    app = FastAPI(title="Store API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(ObservabilityMiddleware)

    @app.exception_handler(NotFoundError)
    def not_found(_: Request, error: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 404)

    @app.exception_handler(OutOfStockError)
    def out_of_stock(_: Request, error: OutOfStockError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 409)

    @app.exception_handler(OperationalError)
    @app.exception_handler(PoolTimeout)
    def database_down(_: Request, error: Exception) -> JSONResponse:
        logger.error("Database unavailable: %s", error)
        return JSONResponse({"detail": "The service is busy. Try again."}, 503)

    @app.get("/orders")
    def list_orders(query: Annotated[OrderFilter, Query()]) -> dict[str, Any]:
        return store.list_orders(query)

    @app.post("/orders", status_code=201)
    def create_order(order: NewOrder) -> dict[str, Any]:
        return store.create_order(order)

    @app.get("/customers/{customer_id}/summary")
    def customer_summary(customer_id: Id) -> dict[str, Any]:
        """Cached. A new order from the customer clears it."""
        return store.customer_summary(customer_id)

    @app.get("/reports/top-products")
    def top_products(days: Annotated[int, Query(ge=1, le=365)] = 30) -> list[dict[str, Any]]:
        """Cached, so it can be up to a minute old."""
        return store.top_products(days)

    @app.get("/health")
    def health() -> dict[str, str]:
        """503 without the database. Without Redis the app still works, only slower."""
        with database.session() as db:
            db.one("SELECT 1")
        if not settings.cache_enabled:
            return {"status": "ok", "cache": "off"}
        up = cache.ping()
        return {"status": "ok" if up else "degraded", "cache": "up" if up else "down"}

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
