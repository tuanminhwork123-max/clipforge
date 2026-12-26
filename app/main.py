from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings, get_settings
from app.routes.clips import router as clips_router
from app.routes.jobs import router as jobs_router
from app.routes.projects import router as projects_router
from app.routes.social import router as social_router
from app.schemas import APIErrorDetail, APIErrorResponse, AppError, SocialPlatform
from app.services.publishers import SocialPublisher, get_publishers
from app.services.publishers.token_store import SocialTokenStore
from app.services.youtube import _ensure_ffmpeg_in_path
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
    token_store: SocialTokenStore | None = None,
    publishers: dict[SocialPlatform, SocialPublisher] | None = None,
) -> FastAPI:
    """Create and configure the ClipForge FastAPI application."""
    active_settings = settings or get_settings()
    _ensure_ffmpeg_in_path(active_settings.ffmpeg_path)
    active_store = store or AppStore(active_settings.data_dir)
    active_token_store = token_store or SocialTokenStore(active_settings.secrets_dir)
    active_publishers = (
        publishers if publishers is not None else get_publishers(active_settings)
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        active_settings.ensure_dirs()
        yield

    application = FastAPI(title="ClipForge", lifespan=lifespan)
    application.state.settings = active_settings
    application.state.store = active_store
    application.state.token_store = active_token_store
    application.state.publishers = active_publishers

    _allowed_hosts = {"127.0.0.1", "localhost", "testserver"}
    _allowed_origins = {"127.0.0.1", "localhost", "testserver"}
    _mutating_methods = {"POST", "PATCH", "PUT", "DELETE"}

    @application.middleware("http")
    async def _local_host_and_origin_guard(request: Request, call_next: Any) -> Any:
        host_header = (request.headers.get("host") or "").strip().lower()
        try:
            hostname = urlparse(f"http://{host_header}").hostname if host_header else None
        except ValueError:
            hostname = None
        if hostname not in _allowed_hosts:
            return _error_response(
                403,
                "FORBIDDEN_HOST",
                "Requests are restricted to localhost addresses.",
            )

        if request.method.upper() in _mutating_methods:
            origin = (request.headers.get("origin") or "").strip()
            if origin:
                try:
                    origin_host = urlparse(origin).hostname
                except ValueError:
                    origin_host = None
                if origin_host not in _allowed_origins:
                    return _error_response(
                        403,
                        "FORBIDDEN_ORIGIN",
                        "Cross-origin state-changing requests are forbidden.",
                    )
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch_site == "cross-site":
                return _error_response(
                    403,
                    "FORBIDDEN_ORIGIN",
                    "Cross-site state-changing requests are forbidden.",
                )

        return await call_next(request)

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

    application.include_router(projects_router)
    application.include_router(clips_router)
    application.include_router(jobs_router)
    application.include_router(social_router)

    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.is_dir():
        application.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @application.get("/", include_in_schema=False)
        def serve_studio() -> FileResponse:
            return FileResponse(web_dir / "index.html")

    return application


app = create_app()
