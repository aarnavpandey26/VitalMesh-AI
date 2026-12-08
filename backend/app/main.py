from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine
import app.models  # noqa: F401
from app.models import DailyConsumption, Department, Hospital, Medicine
from app.services.seed import seed_database


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    Base.metadata.create_all(bind=engine)
    if settings.seed_on_startup:
        with SessionLocal() as db:
            seed_database(db, force=False)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "VitalMesh AI — Healthcare Medicine Supply Intelligence Platform API. "
            "Provides hospital-scoped inventory telemetry, RBAC-protected operations, "
            "and deterministic healthcare network persistence."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Hospital-Scope"],
    )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    @application.middleware("http")
    async def enforce_request_size_limit(request: Request, call_next):
        max_bytes = get_settings().max_request_body_bytes
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > max_bytes:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": f"Request payload exceeds {max_bytes} byte limit."},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )
        return await call_next(request)

    @application.exception_handler(Exception)
    async def safe_unhandled_exception_handler(_request: Request, exc: Exception):
        if get_settings().environment.strip().lower() == "production":
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={"detail": "Internal server error."},
            )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": f"Internal error: {type(exc).__name__}"},
        )

    @application.get("/health", tags=["System"])
    def health_check() -> dict:
        with SessionLocal() as db:
            hospitals_count = db.query(func.count(Hospital.id)).scalar() or 0
            departments_count = db.query(func.count(Department.id)).scalar() or 0
            medicines_count = db.query(func.count(Medicine.id)).scalar() or 0
            consumption_count = db.query(func.count(DailyConsumption.id)).scalar() or 0
        return {
            "status": "ok",
            "service": settings.app_name,
            "version": settings.app_version,
            "environment": settings.environment,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "database": {
                "hospitals": hospitals_count,
                "departments": departments_count,
                "medicines": medicines_count,
                "daily_consumption_records": consumption_count,
            },
        }

    application.include_router(api_router, prefix=settings.api_prefix)
    return application


app = create_app()
