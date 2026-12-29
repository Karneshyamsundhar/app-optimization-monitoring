"""The hosted demo: both versions side by side, on one database, read-only."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

import app.main
import baseline.main

PAGE = Path(__file__).parent / "static" / "index.html"


def create_app() -> FastAPI:
    after = app.main.create_app()
    before = baseline.main.create_app()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Mounted apps do not start by themselves.
        async with after.router.lifespan_context(after), before.router.lifespan_context(before):
            yield

    demo = FastAPI(title="Store API demo", lifespan=lifespan, docs_url=None, openapi_url=None)

    @demo.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            return JSONResponse({"detail": "The demo is read-only."}, 405)
        # The slow version has no input checks, so do not let visitors ask it for huge pages.
        if request.url.path.startswith("/before") and "page_size" in request.query_params:
            return JSONResponse({"detail": "page_size is not allowed here."}, 400)
        return await call_next(request)

    @demo.get("/")
    def page() -> FileResponse:
        return FileResponse(PAGE)

    demo.mount("/before", before)
    demo.mount("/", after)
    return demo
