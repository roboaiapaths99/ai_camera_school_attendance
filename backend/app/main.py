"""
FastAPI application factory and startup/shutdown events.
"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pymongo.errors import PyMongoError

from app.config import get_settings, validate_production_settings
from app.logging import setup_logging, get_logger
from app.database import initialize_database
from app.redis_client import initialize_redis
from app.middleware import RequestLoggingMiddleware
from app.core.constants import API_V1_PREFIX
from app.core.exceptions import AppException
from app.api import health
from app.api.v1 import cameras, detections, metrics, camera_lifecycle, camera_setup, detection_runtime, attendance, production_api, auth_api, student_faces_api, automatic_attendance, staff

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manage application startup and shutdown.
    
    Startup:
    - Initialize settings
    - Setup logging
    - Connect to MongoDB
    - Connect to Redis
    
    Shutdown:
    - Close Redis connection
    - Close MongoDB connection
    """
    # Startup
    logger.info("Starting application...")
    
    settings = get_settings()
    
    validate_production_settings(settings)
    try:
        # Initialize database
        database = initialize_database(settings)
        await database.initialize()
        logger.info("Database initialized")
        
        # Initialize Redis
        redis = initialize_redis(settings)
        if settings.redis.mode != "disabled":
            try:
                await redis.initialize()
                logger.info("Redis initialized")
            except Exception:
                if settings.redis.mode == "required":
                    await redis.close()
                    await database.close()
                    raise
                logger.warning("Optional Redis is unavailable. Local attendance remains available.")
        
        logger.info(f"Application started in {settings.environment} mode")
    except Exception as e:
        logger.error(f"Failed to start application: {e}")
        raise
    
    yield
    
    # Shutdown
    logger.info("Shutting down application...")
    
    try:
        await automatic_attendance.stop_all_runs()
        await detection_runtime.stop_all_workers()
        await camera_lifecycle.stop_all_cameras()
        # Close connections
        if 'database' in locals():
            await database.close()
            logger.info("Database connection closed")
        
        if 'redis' in locals():
            await redis.close()
            logger.info("Redis connection closed")
        
        logger.info("Application shutdown complete")
    except Exception as e:
        logger.error(f"Error during shutdown: {e}")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    
    # Setup logging
    setup_logging(settings)
    
    # Create app
    app = FastAPI(
        title=settings.app_name,
        description="AI-based school attendance system with camera integration",
        version="0.1.0",
        lifespan=lifespan,
    )

    app_file = Path(__file__).resolve()
    frontend_candidates = [
        app_file.parents[2] / "frontend",
        app_file.parents[1] / "frontend",
    ]
    frontend_dir = next((path for path in frontend_candidates if path.exists()), frontend_candidates[0])
    frontend_index = frontend_dir / "index.html"
    if frontend_dir.exists():
        app.mount("/dashboard", StaticFiles(directory=frontend_dir, html=True), name="dashboard")
        assets_dir = frontend_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="dashboard-assets")


        @app.get("/app.js", include_in_schema=False)
        async def frontend_javascript():
            return FileResponse(
                frontend_dir / "app.js",
                media_type="text/javascript",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

        @app.get("/app.css", include_in_schema=False)
        async def frontend_stylesheet():
            return FileResponse(
                frontend_dir / "app.css",
                media_type="text/css",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

    # Add middleware
    app.add_middleware(RequestLoggingMiddleware)
    
    # Exception handlers
    @app.exception_handler(AppException)
    async def app_exception_handler(request, exc: AppException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message},
        )
    
    @app.exception_handler(PyMongoError)
    async def mongo_exception_handler(request, exc: PyMongoError):
        logger.error("MongoDB operation failed (%s)", type(exc).__name__)
        if exc.has_error_label("TransientTransactionError"):
            return JSONResponse(status_code=409, content={"detail": "The data changed during this operation. Reload and retry."})
        if exc.has_error_label("UnknownTransactionCommitResult"):
            return JSONResponse(status_code=503, content={"detail": "Reload to check whether the changes were saved."})
        return JSONResponse(status_code=503, content={"detail": "MongoDB is temporarily unavailable."})

    # Include routers
    app.include_router(health.router)
    app.include_router(camera_lifecycle.router, prefix=API_V1_PREFIX)
    app.include_router(cameras.router, prefix=API_V1_PREFIX)
    app.include_router(camera_setup.router, prefix=API_V1_PREFIX)
    app.include_router(detection_runtime.router, prefix=API_V1_PREFIX)
    app.include_router(attendance.router, prefix=API_V1_PREFIX)
    app.include_router(production_api.router, prefix=API_V1_PREFIX)
    app.include_router(automatic_attendance.router, prefix=API_V1_PREFIX)
    app.include_router(auth_api.router, prefix=API_V1_PREFIX)
    app.include_router(staff.router, prefix=API_V1_PREFIX)
    app.include_router(student_faces_api.router, prefix=API_V1_PREFIX)
    app.include_router(detections.router, prefix=API_V1_PREFIX)
    app.include_router(metrics.router, prefix=API_V1_PREFIX)
    
    # Root endpoint: serve dashboard by default when frontend assets are present
    @app.get("/", include_in_schema=False)
    async def root():
        """Serve the dashboard entrypoint at root, or service metadata if absent."""
        if frontend_index.exists():
            return FileResponse(frontend_index)
        return {
            "service": settings.app_name,
            "version": "0.1.0",
            "status": "running",
            "environment": settings.environment,
        }

    frontend_routes = [
        "/cameras/",
        "/cameras/add",
        "/students/",
        "/students/enroll",
        "/classes/",
        "/attendance/",
        "/attendance/session",
        "/reports/",
        "/users/",
        "/health/",
        "/settings/",
    ]

    async def dashboard_app():
        """Serve the dashboard SPA entrypoint for user-facing dashboard routes."""
        return FileResponse(frontend_index)

    if frontend_index.exists():
        for route in frontend_routes:
            app.add_api_route(route, dashboard_app, methods=["GET"], include_in_schema=False)

    allowed_origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
    if settings.environment == "development":
        allowed_origins.extend(["http://127.0.0.1:3000", "http://localhost:3000"])
    if allowed_origins:
        # Keep CORS headers on error responses generated by ServerErrorMiddleware.
        app.middleware_stack = CORSMiddleware(
            app=app.build_middleware_stack(),
            allow_origins=allowed_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    
    logger.info("FastAPI application created")
    
    return app


app = create_app()
