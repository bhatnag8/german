from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import boto3
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from .cache import (
    BackendUnavailable,
    DisabledSharedCache,
    LocalCache,
    S3SharedCache,
)
from .config import Settings
from .logging_config import configure_logging
from .polly import DisabledSynthesizer, PollySynthesizer
from .security import RateLimiter, client_identity, token_is_valid
from .service import AudioService, GenerationBusy
from .text import InvalidText

logger = logging.getLogger("german_audio.api")


def build_service(settings: Settings) -> AudioService:
    local = LocalCache(
        settings.local_cache_dir, extension=settings.polly_output_format
    )
    if not settings.aws_configured:
        return AudioService(
            settings, local, DisabledSharedCache(), DisabledSynthesizer()
        )

    session = boto3.session.Session(region_name=settings.aws_region)
    return AudioService(
        settings,
        local,
        S3SharedCache(session.client("s3"), settings),
        PollySynthesizer(session.client("polly"), settings),
    )


def create_app(
    settings: Settings | None = None, service: AudioService | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging(settings.log_level)
    service = service or build_service(settings)
    limiter = RateLimiter(
        settings.rate_limit_requests, settings.rate_limit_window_seconds
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        settings.local_cache_dir.mkdir(parents=True, exist_ok=True)
        yield

    app = FastAPI(
        title="German Audio",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.audio_service = service

    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        request_id = request.headers.get("x-request-id", uuid4().hex)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "request_failed",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                },
            )
            raise
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "request_complete",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )
        return response

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        if not service.ready:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "reason": "AWS is not configured"},
            )
        return {"status": "ready"}

    @app.get("/v1/audio")
    async def audio(
        request: Request,
        text: str = Query(min_length=1),
    ):
        if not token_is_valid(request, settings.api_token):
            raise HTTPException(status_code=401, detail="invalid API token")
        identity = client_identity(request, settings.trust_x_forwarded_for)
        if not await limiter.allow(identity):
            raise HTTPException(
                status_code=429,
                detail="rate limit exceeded",
                headers={"Retry-After": str(settings.rate_limit_window_seconds)},
            )
        try:
            result = await service.get(text)
        except InvalidText as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except GenerationBusy as exc:
            raise HTTPException(
                status_code=503, detail=str(exc), headers={"Retry-After": "1"}
            ) from exc
        except BackendUnavailable as exc:
            logger.warning("backend_unavailable", extra={"error": str(exc)})
            raise HTTPException(
                status_code=503, detail="audio backend is temporarily unavailable"
            ) from exc

        headers = {
            # The S3 object is immutable because its key contains the audio
            # version. This API URL does not, so clients must periodically
            # revalidate it to pick up a future server-side audio version.
            "Cache-Control": "public, max-age=86400, stale-while-revalidate=604800",
            "ETag": f'"{result.key}"',
            "X-German-Audio-Key": result.key,
            "X-German-Audio-Version": settings.cache_version,
            "X-German-Cache": result.cache_status,
            "X-Content-Type-Options": "nosniff",
        }
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        return Response(
            content=result.audio,
            media_type=result.content_type,
            headers=headers,
        )

    return app


app = create_app()
