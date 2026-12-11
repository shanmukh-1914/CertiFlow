"""CertiFlow FastAPI application entry point."""

import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.routes.auth import router as auth_router
from backend.routes.certificates import (
    authenticity_router,
    router as certificates_router,
)

load_dotenv()

APP_TITLE = "CertiFlow API"
APP_VERSION = "1.0.0"
APP_DESCRIPTION = (
    "Backend API for CertiFlow, an intelligent certificate processing, "
    "OCR extraction, and semantic management platform."
)

OPENAPI_TAGS = [
    {
        "name": "System",
        "description": "Root information and service health check endpoints.",
    },
    {
        "name": "Authentication",
        "description": "User registration, JWT login, and protected user profile endpoints.",
    },
    {
        "name": "Certificates",
        "description": "Protected certificate file upload, listing, and deletion endpoints.",
    },
    {
        "name": "Authenticity",
        "description": "Issuer-backed certificate authenticity checks and supported issuer help.",
    },
]


class RootResponse(BaseModel):
    """Response schema for the root endpoint."""

    message: str = Field(..., description="Welcome message.", examples=["Welcome to CertiFlow API"])
    status: str = Field(..., description="Current API status.", examples=["running"])
    version: str = Field(..., description="API semantic version.", examples=["1.0.0"])


class HealthResponse(BaseModel):
    """Response schema for the health check endpoint."""

    status: str = Field(..., description="Service health indicator.", examples=["healthy"])
    service: str = Field(..., description="Service name.", examples=[APP_TITLE])
    version: str = Field(..., description="API semantic version.", examples=[APP_VERSION])


def resolve_cors_origins() -> list[str]:
    """Resolve allowed CORS origins based on ENVIRONMENT/APP_ENV and CORS_ORIGINS."""
    environment = os.getenv("ENVIRONMENT", os.getenv("APP_ENV", "development")).strip().lower()
    default_dev_origins = "http://127.0.0.1:5500,http://localhost:5500"
    cors_origins_raw = os.getenv(
        "CORS_ORIGINS",
        "" if environment == "production" else default_dev_origins,
    )
    cors_origins = [origin.strip() for origin in cors_origins_raw.split(",") if origin.strip()]
    if environment == "production":
        if not cors_origins or any("*" in origin for origin in cors_origins):
            raise RuntimeError(
                "CORS_ORIGINS must be explicitly configured with non-wildcard origin(s) in production."
            )
        return cors_origins
    return cors_origins or ["http://127.0.0.1:5500", "http://localhost:5500"]


def create_application() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    import backend.models  # noqa: F401
    from backend.database import Base, engine

    Base.metadata.create_all(bind=engine)

    application = FastAPI(
        title=APP_TITLE,
        description=APP_DESCRIPTION,
        version=APP_VERSION,
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolve_cors_origins(),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get(
        "/",
        response_model=RootResponse,
        tags=["System"],
        summary="API root",
        description="Returns basic service metadata and confirms the API is running.",
    )
    async def read_root() -> RootResponse:
        return RootResponse(
            message="Welcome to CertiFlow API",
            status="running",
            version=APP_VERSION,
        )

    @application.get(
        "/health",
        response_model=HealthResponse,
        tags=["System"],
        summary="Health check",
        description="Returns the current operational health status of the API.",
    )
    async def health_check() -> HealthResponse:
        return HealthResponse(
            status="healthy",
            service=APP_TITLE,
            version=APP_VERSION,
        )

    application.include_router(auth_router)
    application.include_router(certificates_router)
    application.include_router(authenticity_router)

    return application


app = create_application()
