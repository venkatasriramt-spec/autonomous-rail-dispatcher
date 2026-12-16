"""
backend/main.py
Master FastAPI application for the Autonomous Rail Dispatcher v2 platform.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import DEFAULT_DAY, DEFAULT_MODEL, FRONTEND_DIST_DIR
from backend.core.network_geometry import parse_network_geometry
from backend.core.session_manager import session_manager
from backend.routers import (
    analytics_router,
    disruption_router,
    network_router,
    overrides_router,
    simulation_router,
    timetable_router,
    websocket_router,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("railway_api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting Autonomous Rail Dispatcher v2 API...")
    loop = asyncio.get_running_loop()
    session_manager.set_event_loop(loop)

    try:
        parse_network_geometry()
        from backend.routers.network import _ensure_network_bytes
        _ensure_network_bytes()
        logger.info("Pre-loaded 149-station rail network & gzipped geometry cache.")
    except Exception as e:
        logger.warning(f"Failed pre-loading network geometry: {e}")

    env_day = os.environ.get("SIM_DAY")
    env_model = os.environ.get("SIM_MODEL")
    env_speed = os.environ.get("SIM_SPEED")
    if any([env_day, env_model, env_speed]):
        sess = session_manager.get_or_create("default")
        sess.sim_manager.configure(
            day=env_day or DEFAULT_DAY,
            model=env_model or DEFAULT_MODEL,
            speed=float(env_speed) if env_speed else None,
        )

    yield

    logger.info("Shutting down Autonomous Rail Dispatcher API...")
    session_manager.cleanup_all()


app = FastAPI(
    title="Autonomous Rail Dispatcher Platform API",
    description=(
        "Full-stack FastAPI + WebSocket simulation server for the pure-Python 149-station "
        "1D physics & interlocking RailSimulator and Entity-Attention PPO dispatchers."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(GZipMiddleware, minimum_size=1000)

cors_origins_env = os.environ.get("CORS_ORIGINS", "")
allow_origins = (
    [o.strip() for o in cors_origins_env.split(",") if o.strip()]
    if cors_origins_env
    else [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(simulation_router)
app.include_router(network_router)
app.include_router(timetable_router)
app.include_router(disruption_router)
app.include_router(overrides_router)
app.include_router(analytics_router)
app.include_router(websocket_router)


@app.get("/health", tags=["Health"])
def health_check() -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "engine": "python_physics_v2",
            "active_sessions": len(session_manager.list_sessions()),
        }
    )


if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(request: Request, full_path: str):
        if full_path.startswith(("api/", "ws/")):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        dist_root = FRONTEND_DIST_DIR.resolve()
        if full_path and candidate.is_file() and dist_root in candidate.parents:
            return FileResponse(str(candidate))
        index_file = FRONTEND_DIST_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(str(index_file))
        return JSONResponse({"detail": "Frontend bundle not found"}, status_code=404)
