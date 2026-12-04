"""Aegis-CP FastAPI application factory and lifespan orchestration."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.api.audit import router as audit_router
from app.api.copilot import router as copilot_router
from app.api.files import router as files_router
from app.api.dashboard import router as dashboard_router
from app.api.hitl import router as hitl_router
from app.api.keys import router as keys_router
from app.api.policies import router as policies_router
from app.api.registry import router as registry_router
from app.api.system import router as system_router
from app.api.telemetry import router as telemetry_router
from app.config import get_settings
from app.database import AsyncSessionLocal, check_database, dispose_engine, init_models
from app.gateway import gateway_router
from app.models import RoutingPolicy
from app.registry import ModelRegistrySync
from app.security import ensure_bootstrap_admin
from app.telemetry import CloudClient, HardwareMonitor, OllamaClient, ProviderHealthMonitor

logger = logging.getLogger("aegis")

# Safe inbound request-id token (no whitespace, no header injection).
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9_.:\-]{1,64}")


# ------------------------------------------------------------------ logging
def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s :: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


# ------------------------------------------------------------ default policy
async def seed_default_policies() -> None:
    async with AsyncSessionLocal() as session:
        existing = await session.scalar(select(func.count(RoutingPolicy.id)))
        if existing:
            return
        session.add_all(
            [
                RoutingPolicy(
                    name="local-first",
                    description="Default guardrail: run on Ollama unless a cloud model is explicitly requested.",
                    priority=100,
                    match_pattern="*",
                    strategy="auto",
                    require_approval=False,
                    is_active=True,
                ),
                RoutingPolicy(
                    name="cloud-embeddings",
                    description="Route embedding requests to the cloud provider when it is configured.",
                    priority=50,
                    match_pattern="text-embedding*",
                    strategy="cloud",
                    require_approval=False,
                    is_active=True,
                ),
            ]
        )
        await session.commit()
        logger.info("seeded default routing policies")


# --------------------------------------------------------- background loops
async def _telemetry_loop(app: FastAPI, interval: float) -> None:
    while True:
        try:
            await app.state.hardware.sample()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("telemetry sample failed: %s", exc)
        await asyncio.sleep(interval)


async def _registry_loop(app: FastAPI, interval_seconds: float) -> None:
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            async with AsyncSessionLocal() as session:
                result = await app.state.registry_sync.sync(session)
                await session.commit()
                app.state.last_sync_result = result
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("periodic registry sync failed: %s", exc)


async def _health_loop(app: FastAPI, interval: float) -> None:
    while True:
        try:
            await app.state.health.refresh(app.state.ollama, app.state.cloud)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("provider health refresh failed: %s", exc)
        await asyncio.sleep(interval)


# ------------------------------------------------------------------- lifespan
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info("starting %s v%s (%s)", settings.app_name, settings.app_version, settings.environment)

    await init_models()

    app.state.started_monotonic = time.monotonic()
    app.state.ollama = OllamaClient(
        settings.ollama_base_url,
        timeout_seconds=settings.ollama_timeout_seconds,
        default_model=settings.ollama_default_model,
    )
    app.state.cloud = CloudClient(
        settings.cloud_base_url,
        settings.cloud_api_key,
        timeout_seconds=settings.cloud_timeout_seconds,
        default_model=settings.cloud_default_model,
    )
    app.state.health = ProviderHealthMonitor(ttl_seconds=float(settings.provider_health_ttl_seconds))
    app.state.hardware = HardwareMonitor(history_points=settings.telemetry_history_points)
    app.state.registry_sync = ModelRegistrySync(app.state.ollama, app.state.cloud, app.state.health)
    app.state.last_sync_result = None
    app.state.copilot_memory = {}

    async with AsyncSessionLocal() as session:
        bootstrap_key = await ensure_bootstrap_admin(session)
        if bootstrap_key:
            logger.warning("bootstrap administrator key issued (shown once in logs/file)")
    await seed_default_policies()

    try:
        await app.state.health.refresh(app.state.ollama, app.state.cloud)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("initial provider health check failed: %s", exc)

    if settings.registry_sync_on_startup:
        try:
            async with AsyncSessionLocal() as session:
                app.state.last_sync_result = await app.state.registry_sync.sync(session)
                await session.commit()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("startup registry sync failed: %s", exc)

    tasks = [
        asyncio.create_task(
            _telemetry_loop(app, float(settings.telemetry_interval_seconds)), name="aegis-telemetry"
        ),
        asyncio.create_task(
            _registry_loop(app, float(settings.registry_sync_interval_minutes) * 60.0),
            name="aegis-registry",
        ),
        asyncio.create_task(
            _health_loop(app, float(settings.ollama_health_interval_seconds)), name="aegis-health"
        ),
    ]
    logger.info("background workers started: telemetry, registry, provider health")

    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await app.state.ollama.close()
        await app.state.cloud.close()
        await dispose_engine()
        logger.info("shutdown complete")


# --------------------------------------------------------------------- app
def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Local-first AI control plane: OpenAI-compatible gateway, hybrid routing, "
            "zero-trust security, FinOps quotas and an AI administrator copilot."
        ),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-Id", "X-Aegis-Request-Id"],
        expose_headers=[
            "X-Aegis-Request-Id",
            "X-Aegis-Provider",
            "X-Aegis-Model",
            "X-Aegis-Degraded",
            "X-Aegis-Risk-Score",
            "X-Aegis-Cost-USD",
            "X-Aegis-Policy",
            "X-Aegis-Budget-Remaining",
        ],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        # Never trust an unsanitized client-supplied request id (header injection
        # / log poisoning). Accept a short, safe token or mint our own.
        raw_request_id = (request.headers.get("x-request-id") or "").strip()
        request_id = raw_request_id if _SAFE_REQUEST_ID.fullmatch(raw_request_id) else uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Aegis-Request-Id"] = request_id
        response.headers["X-Aegis-Elapsed-Ms"] = f"{(time.perf_counter() - started) * 1000:.1f}"
        return response

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if settings.environment == "production":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:  # pragma: no cover
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "message": "An internal error occurred. Check the server log for the request id.",
                    "type": "internal_error",
                    "code": "internal_error",
                    "request_id": getattr(request.state, "request_id", None),
                }
            },
        )

    @app.get("/healthz", tags=["System"])
    async def healthz() -> dict[str, object]:
        return {
            "status": "ok" if await check_database() else "degraded",
            "version": settings.app_version,
            "environment": settings.environment,
        }

    app.include_router(gateway_router)
    for router in (
        system_router,
        dashboard_router,
        keys_router,
        audit_router,
        policies_router,
        registry_router,
        telemetry_router,
        copilot_router,
        hitl_router,
        files_router,
    ):
        app.include_router(router)

    dist = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
    if dist.is_dir():
        from fastapi.staticfiles import StaticFiles
        from starlette.exceptions import HTTPException as StarletteHTTPException

        class SPAStaticFiles(StaticFiles):
            """Static hosting with SPA fallback for client-side routing.

            Unknown non-API paths fall back to ``index.html``; ``/api`` and
            ``/v1`` namespaces keep returning 404 so API consumers never
            receive HTML.
            """

            async def get_response(self, path: str, scope):  # type: ignore[override]
                try:
                    return await super().get_response(path, scope)
                except StarletteHTTPException as exc:
                    normalized = path.replace("\\", "/").lstrip("/")
                    if exc.status_code == 404 and not (
                        normalized.startswith("api/") or normalized.startswith("v1/")
                    ):
                        return await super().get_response("index.html", scope)
                    raise

        app.mount("/", SPAStaticFiles(directory=str(dist), html=True), name="mission-control")
        logger.info("serving Mission Control from %s", dist)

    return app


app = create_app()



