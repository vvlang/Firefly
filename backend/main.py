import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import STATIC_DIR
from backend.db import init_db
from backend.routers import analytics, charges, settings, trips, vehicle
from backend.services.collector import collector

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    collector.start()
    yield
    await collector.stop()


app = FastAPI(
    title="FireflyMate",
    description="蔚来萤火虫 (firefly) 私有化车联网记录与能耗分析中心",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(vehicle.router)
app.include_router(trips.router)
app.include_router(charges.router)
app.include_router(analytics.router)
app.include_router(settings.router)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "adapter": collector.get_active_adapter_name(),
        "last_poll_at": collector.last_poll_at,
        "last_error": collector.last_error,
    }


if STATIC_DIR.exists() and (STATIC_DIR / "index.html").exists():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        target = STATIC_DIR / full_path
        if full_path and target.exists() and target.is_file():
            return FileResponse(str(target))
        return FileResponse(str(STATIC_DIR / "index.html"))
