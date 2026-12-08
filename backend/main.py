"""CertiFlow FastAPI application entry point."""

import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.routes.auth import router as auth_router
from backend.routes.certificates import router as certificates_router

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


def create_application() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    application = FastAPI(
        title=APP_TITLE,
        description=APP_DESCRIPTION,
        version=APP_VERSION,
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    cors_origins_raw = os.getenv("CORS_ORIGINS", "*")
    cors_origins = [origin.strip() for origin in cors_origins_raw.split(",") if origin.strip()]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or ["*"],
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

    return application


app = create_application()
