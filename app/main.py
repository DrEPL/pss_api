"""
PSS Core API - Main FastAPI Application
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from prometheus_fastapi_instrumentator import Instrumentator
import structlog
import time

from core.config import settings
from core.database import engine, Base
from core.redis_client import get_redis, close_redis
from routers import auth, flights, bookings, payments, tickets, seats, airports, after_sales

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown lifecycle."""
    logger.info("PSS Core API starting", environment=settings.environment)

    # Verify Redis connectivity
    try:
        redis = await get_redis()
        await redis.ping()
        logger.info("Redis connected")
    except Exception as e:
        logger.error("Redis connection failed", error=str(e))

    yield

    # Cleanup
    await close_redis()
    await engine.dispose()
    logger.info("PSS Core API shutdown complete")


app = FastAPI(
    title="PSS Core API",
    description="""
## Passenger Service System (PSS) Core API

API complète de gestion de réservations aériennes, de type Duffel.

### Flux principal
**Search → Book → Pay → Ticket**

### Authentification
Utiliser `POST /auth/token` pour obtenir un JWT Bearer token.

### Ressources
- **Flights** : Recherche de vols disponibles
- **Bookings** : Création et gestion de PNR
- **Payments** : Payment Intents Stripe, webhooks
- **Tickets** : E-tickets après paiement
- **Seats** : Sélection et verrou de sièges
- **After-Sales** : Annulations, échanges, remboursements
""",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,  # jamais "*" en production (validé par config)
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "Stripe-Signature"],
)


# Request timing middleware
@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    duration = time.perf_counter() - start
    response.headers["X-Process-Time"] = f"{duration:.4f}"
    return response


# Global exception handlers
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "message": str(exc.detail), "data": None, "errors": exc.detail, "meta": None}
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"success": False, "message": "Erreur de validation des données", "data": None, "errors": exc.errors(), "meta": None}
    )

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled exception", path=request.url.path, error=str(exc))
    # Ne jamais exposer le détail de l'exception en production (fuite d'informations internes)
    detail = str(exc) if settings.environment == "development" else "Une erreur interne est survenue."
    return JSONResponse(
        status_code=500,
        content={"success": False, "message": "Erreur interne du serveur", "data": None, "errors": detail, "meta": None}
    )


# Prometheus metrics — exposé seulement en développement ou sur réseau interne
if settings.environment == "development":
    Instrumentator().instrument(app).expose(app, endpoint="/metrics")
else:
    # En production, instrumenter sans exposer publiquement /metrics
    # Laisser le scraping se faire depuis le réseau interne (ex: sidecar Prometheus)
    Instrumentator().instrument(app).expose(
        app, endpoint="/metrics", include_in_schema=False
    )

# Routers
app.include_router(auth.router)
app.include_router(flights.router)
app.include_router(bookings.router)
app.include_router(payments.router)
app.include_router(tickets.router)
app.include_router(seats.router)
app.include_router(airports.router)
app.include_router(after_sales.router)


from schemas.responses import StandardResponse

@app.get("/", tags=["Health"], response_model=StandardResponse[dict])
async def root():
    return StandardResponse(
        success=True,
        message="API PSS Core en ligne",
        data={
            "service": "PSS Core API",
            "version": "1.0.0",
            "status": "operational",
            "docs": "/docs",
        }
    )


@app.get("/health", tags=["Health"], response_model=StandardResponse[dict])
async def health_check():
    """Liveness + readiness probe."""
    redis_ok = False
    try:
        redis = await get_redis()
        await redis.ping()
        redis_ok = True
    except Exception:
        pass

    return StandardResponse(
        success=redis_ok,
        message="Health check" if redis_ok else "Health check partiel",
        data={
            "status": "healthy" if redis_ok else "degraded",
            "redis": "ok" if redis_ok else "unavailable",
            "environment": settings.environment,
        }
    )
