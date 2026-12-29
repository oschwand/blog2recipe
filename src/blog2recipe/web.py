"""Serve the web interface and a JSON API on top of the pipeline.

One FastAPI application does it all: it hands out the three static files of the
interface (``static/``, no build step) and answers ``POST /api/extract`` with the
same :class:`~blog2recipe.schema.ExtractionReport` the command line prints with
``--format json``. Extractions run on a single worker thread, one at a time, so a
page is never fetched nor read by the model concurrently with another.

Errors come back as ``{"error": {"code", "message", "hint", ...}}``, whatever
their status: a page that cannot be fetched is a 422, a model failure a 500, a
request that waits too long a 504, a queue that is full a 429.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import dspy
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, HttpUrl

from .errors import Blog2RecipeError, ExtractionError, FetchError
from .fetch import DEFAULT_MAX_BYTES, DEFAULT_TIMEOUT_MS, StageCallback
from .pipeline import extract_recipe
from .schema import ExtractionReport

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_REQUEST_TIMEOUT_S = 300.0
DEFAULT_MAX_PENDING = 2
RETRY_AFTER_S = 5

Extractor = Callable[[str], ExtractionReport]


@dataclass(frozen=True)
class WebSettings:
    """What one request needs: the model, the fetch limits, and how long to wait."""

    lm: dspy.BaseLM
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    max_bytes: int = DEFAULT_MAX_BYTES
    obey_robots: bool = False
    request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S
    max_pending: int = DEFAULT_MAX_PENDING


class ApiError(Exception):
    """An error reported as JSON: a ``code`` for the client, a ``message`` for the reader."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        hint: str | None = None,
        extra: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint
        self.extra = dict(extra or {})

    def content(self) -> dict[str, object]:
        error: dict[str, object] = {"code": self.code, "message": self.message}
        if self.hint is not None:
            error["hint"] = self.hint
        error.update(self.extra)
        return {"error": error}


class ExtractWorker:
    """Runs extractions one at a time on a dedicated thread.

    ``extract_recipe`` is safe from any thread (it uses ``dspy.context``); the
    single thread is here so that two requests never fetch a page or call the
    model at the same time, and ``max_pending`` bounds how many requests may
    wait for it. ``extract`` replaces the pipeline, for the tests.
    """

    settings: WebSettings
    _extract: Extractor | None
    _executor: ThreadPoolExecutor
    _slots: threading.BoundedSemaphore

    def __init__(self, settings: WebSettings, extract: Extractor | None = None) -> None:
        self.settings = settings
        self._extract = extract
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="extract")
        self._slots = threading.BoundedSemaphore(settings.max_pending)

    async def extract(self, url: str) -> ExtractionReport:
        """Run the extraction for ``url``, giving up on it after ``request_timeout_s``.

        Giving up only abandons the wait: the thread finishes the stale job
        before taking the next one.
        """

        if not self._slots.acquire(blocking=False):
            raise ApiError(
                429,
                "busy",
                f"{self.settings.max_pending} request(s) already waiting for the extractor",
            )
        loop = asyncio.get_running_loop()
        try:
            return await asyncio.wait_for(
                loop.run_in_executor(self._executor, self._run, url),
                timeout=self.settings.request_timeout_s,
            )
        except TimeoutError:
            raise ApiError(
                504,
                "timeout",
                f"gave up after {self.settings.request_timeout_s:g} s; the extraction keeps running on the server",
            ) from None
        finally:
            self._slots.release()

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _run(self, url: str) -> ExtractionReport:
        if self._extract is not None:
            return self._extract(url)
        return extract_recipe(
            url,
            lm=self.settings.lm,
            timeout_ms=self.settings.timeout_ms,
            max_bytes=self.settings.max_bytes,
            obey_robots=self.settings.obey_robots,
            on_stage=self._log_stage,
        )

    @staticmethod
    def _log_stage(message: str) -> None:
        logger.info("%s", message)


class ExtractRequest(BaseModel):
    url: HttpUrl


def create_app(settings: WebSettings, *, extract: Extractor | None = None) -> FastAPI:
    """The application: the API routes first, then the static interface."""

    worker = ExtractWorker(settings, extract)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        yield
        worker.close()

    app = FastAPI(
        title="blog2recipe",
        version=version("blog2recipe"),
        description="Turn recipe blog pages into grounded lists of ingredients and instructions.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.worker = worker

    @app.exception_handler(ApiError)
    async def report_api_error(request: Request, error: ApiError) -> JSONResponse:
        headers = {"Retry-After": str(RETRY_AFTER_S)} if error.status == 429 else None
        return JSONResponse(status_code=error.status, content=error.content(), headers=headers)

    @app.exception_handler(RequestValidationError)
    async def report_validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": {"code": "validation", "message": _validation_message(error)}})

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": version("blog2recipe")}

    @app.post("/api/extract", response_model=ExtractionReport)
    async def extract_page(request: ExtractRequest) -> ExtractionReport:
        try:
            return await worker.extract(str(request.url))
        except FetchError as error:
            raise ApiError(422, "fetch", str(error), extra={"http_status": error.http_status}) from error
        except ExtractionError as error:
            raise ApiError(500, "model", str(error), hint=error.hint) from error
        except Blog2RecipeError as error:
            raise ApiError(500, "internal", str(error)) from error

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def serve(app: FastAPI, *, host: str, port: int) -> None:
    """Run ``app`` with uvicorn until interrupted; a busy port exits 1 after uvicorn's message."""

    uvicorn.run(app, host=host, port=port)


def _validation_message(error: RequestValidationError) -> str:
    parts = []
    for item in error.errors():
        details: dict[str, Any] = item
        location = ".".join(str(part) for part in details.get("loc", ()) if isinstance(part, str) and part != "body") or "body"
        parts.append(f"{location}: {details.get('msg', 'invalid value')}")
    return "; ".join(parts) or "invalid request body"


__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_MAX_PENDING",
    "DEFAULT_PORT",
    "DEFAULT_REQUEST_TIMEOUT_S",
    "STATIC_DIR",
    "ApiError",
    "ExtractRequest",
    "ExtractWorker",
    "Extractor",
    "WebSettings",
    "create_app",
    "serve",
]
