from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings, get_settings
from app.schemas import APIErrorDetail, APIErrorResponse, AppError
from app.store import AppStore


_HTTP_STATUS_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
}


def _error_response(
    status_code: int, code: str, message: str, details: Any = None
) -> JSONResponse:
    payload = APIErrorResponse(
        error=APIErrorDetail(code=code, message=message, details=details)
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump(by_alias=True))


def create_app(
    store: AppStore | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    """Create and configure the ClipForge FastAPI application."""
    active_settings = settings or get_settings()
    active_store = store or AppStore(active_settings.data_dir)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        active_settings.ensure_dirs()
        yield

    application = FastAPI(title="ClipForge", lifespan=lifespan)
    application.state.settings = active_settings
    application.state.store = active_store

    @application.exception_handler(AppError)
    async def _handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return _error_response(exc.status_code, exc.code, exc.message, exc.details)

    @application.exception_handler(StarletteHTTPException)
    async def _handle_http_error(
        _: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _HTTP_STATUS_CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        return _error_response(exc.status_code, code, str(exc.detail))

    @application.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _error_response(
            422,
            "VALIDATION_ERROR",
            "Request validation failed",
            jsonable_encoder(exc.errors()),
        )

    @application.exception_handler(Exception)
    async def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
        return _error_response(
            500,
            "INTERNAL_ERROR",
            "An unexpected internal error occurred.",
        )

    @application.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "ffmpegReady": active_settings.ffmpeg_ready,
            "nvencAvailable": active_settings.nvenc_available,
            "cudaAvailable": active_settings.cuda_available,
            "geminiConfigured": active_settings.gemini_configured,
        }

    @application.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        project = active_store.get_project(project_id)
        if project is None:
            raise AppError(404, "NOT_FOUND", f"Project '{project_id}' not found")
        return project.model_dump(by_alias=True)

    return application


app = create_app()
