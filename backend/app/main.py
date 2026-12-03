from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from sqlalchemy import text

from app.config import get_database_url, get_settings, is_auth_required, resolve_runtime_mode, validate_runtime_configuration
from app.database import SessionLocal, engine
from app.migrations import run_migrations
from app.providers.cswatch import CSWatchProvider
from app.providers.external import FaceitProvider, LeetifyProvider
from app.providers.steam import SteamProvider
from app.routes.platform import router as platform_router
from app.routes.players import router as players_router
from app.routes.rooms import router as rooms_router
from app.services import scheduler
from app.services.player_service import get_or_create_default_community


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_runtime_configuration()
    run_migrations(engine)
    db = SessionLocal()
    try:
        get_or_create_default_community(db)
    finally:
        db.close()
    scheduler.start_background_scheduler()
    try:
        yield
    finally:
        await scheduler.stop_background_scheduler()


settings = get_settings()

app = FastAPI(
    title="StackForge API",
    version="0.1.0",
    description="Private CS2 5v5 match organizer and deterministic 126-partition team balancer.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(players_router)
app.include_router(rooms_router)
app.include_router(platform_router)


def _resolve_frontend_dist() -> Path | None:
    override = (os.getenv("STACKFORGE_FRONTEND_DIST") or "").strip()
    candidates = [Path(override)] if override else []
    candidates.append(Path(__file__).resolve().parents[2] / "frontend" / "dist")
    for cand in candidates:
        if (cand / "index.html").is_file():
            return cand
    return None


FRONTEND_DIST = _resolve_frontend_dist()


@app.get("/api/health")
def health():
    sched = scheduler.get_scheduler_health()
    mode = resolve_runtime_mode()
    db_backend = "sqlite" if get_database_url().startswith("sqlite") else "postgresql"
    db_ok = True
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "runtime_mode": mode,
        "auth_required": is_auth_required(),
        "database_backend": db_backend,
        "database_connected": db_ok,
        "persistence": "external_postgresql" if db_backend == "postgresql" else "local_sqlite",
        "refresh_strategy": "request_driven_ttl" if mode == "HOSTED_FREE" else "background_and_ttl",
        "providers": {
            "steam": "configured" if SteamProvider().is_configured else "not_configured",
            "faceit": "configured" if FaceitProvider().is_configured else "not_configured",
            "leetify": "keyless_public_ready" if not LeetifyProvider().api_key else "configured",
            "cswatch": "public_ready",
        },
        "map_policy": "random_no_picker",
        "frontend_bundle": "mounted" if FRONTEND_DIST else "api_only",
        "scheduler": sched["status"],
        "scheduler_detail": sched,
    }


if FRONTEND_DIST is not None:
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        target = (FRONTEND_DIST / full_path).resolve()
        if full_path and target.is_file() and FRONTEND_DIST.resolve() in target.parents:
            return FileResponse(target)
        return FileResponse(FRONTEND_DIST / "index.html")
