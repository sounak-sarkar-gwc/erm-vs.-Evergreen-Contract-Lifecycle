"""
FastAPI application entrypoint for the AG-003 Term vs. Evergreen Contract
Lifecycle agent.

Startup seeds the in-memory store by running the LangGraph pipeline once
over the bundled contracts feed, so `GET /api/v1/contracts` has data
immediately without a manual POST /run first.
"""
from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import ConfigError, get_settings
from app.exceptions import (
    AG003Error,
    DataValidationError,
    InvalidActionStateError,
    PipelineExecutionError,
    RecordNotFoundError,
)
from app.graph.build_graph import run_pipeline
from app.models.schemas import ErrorResponse
from app.routers import contracts, health
from app.storage.store import contract_store

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("ag003.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    try:
        result = run_pipeline(settings, use_llm_narration=settings.groq_enabled)
        contract_store.bulk_upsert(result.contracts)
        logger.info(
            "Startup seed run complete: %d contracts (%d evergreen, %d healthy, "
            "%d renewal workflow, %d lapsed), llm_narration_used=%s fallback_count=%d",
            result.summary.contracts_processed,
            result.summary.evergreen_count,
            result.summary.healthy_count,
            result.summary.renewal_workflow_count,
            result.summary.lapsed_count,
            result.summary.llm_narration_used,
            result.summary.llm_fallback_count,
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "Startup seed run failed; API will start with an empty store. "
            "POST /api/v1/contracts/run to retry manually."
        )
    yield


def create_app() -> FastAPI:
    try:
        settings = get_settings()
    except ConfigError as exc:
        raise SystemExit(f"Invalid AG-003 configuration: {exc}") from exc

    app = FastAPI(
        title="RevGuard AG-003 — Term vs. Evergreen Contract Lifecycle Agent",
        description=(
            "Watches term-based contracts toward expiry and routes them to renewal "
            "or decommission, using deterministic date-arithmetic rules (no LLM) -- "
            "Evergreen contracts are excluded from expiry logic entirely. A Groq-backed "
            "LangGraph node -- guardrailed against fabricated numbers/dates -- writes "
            "only the human-readable escalation note."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        request_id = str(uuid.uuid4())
        start = time.perf_counter()
        request.state.request_id = request_id
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error while processing request %s", request_id)
            raise
        duration_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "%s %s -> %d (%.1f ms) [%s]",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            request_id,
        )
        return response

    def _err(request: Request, status_code: int, error: str, detail: str) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        payload = ErrorResponse(error=error, detail=detail, request_id=request_id)
        return JSONResponse(status_code=status_code, content=payload.model_dump())

    @app.exception_handler(DataValidationError)
    async def handle_data_validation_error(request: Request, exc: DataValidationError):
        return _err(request, 400, "data_validation_error", str(exc))

    @app.exception_handler(RecordNotFoundError)
    async def handle_not_found(request: Request, exc: RecordNotFoundError):
        return _err(request, 404, "record_not_found", str(exc))

    @app.exception_handler(InvalidActionStateError)
    async def handle_invalid_action(request: Request, exc: InvalidActionStateError):
        return _err(request, 409, "invalid_action_state", str(exc))

    @app.exception_handler(PipelineExecutionError)
    async def handle_pipeline_error(request: Request, exc: PipelineExecutionError):
        return _err(request, 502, "pipeline_execution_error", str(exc))

    @app.exception_handler(AG003Error)
    async def handle_generic_ag003_error(request: Request, exc: AG003Error):
        return _err(request, 400, "ag003_error", str(exc))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        return _err(request, 422, "request_validation_error", str(exc.errors()))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        request_id = getattr(request.state, "request_id", "unknown")
        logger.exception("Unhandled exception for request_id=%s", request_id)
        return _err(
            request,
            500,
            "internal_server_error",
            "An unexpected error occurred. It has been logged for investigation.",
        )

    app.include_router(health.router)
    app.include_router(contracts.router)

    return app


app = create_app()
