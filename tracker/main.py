from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path
import uvicorn
import os
from dotenv import load_dotenv

# Load .env from project root before other imports that need env vars
PROJECT_ROOT = Path(__file__).parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=True)

from tracker.api import soar, dashboard
from tracker.db import init_db, seed_past_incidents
from tracker.supervisor import init_supervisor


app = FastAPI(title="Bug-SOAR Tracker", version="1.0.0")

# CORS for n8n and local dev
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(soar.router)
app.include_router(dashboard.router)

# Static files for dashboard
templates_dir = Path(__file__).parent / "templates"
if templates_dir.exists():
    app.mount("/static", StaticFiles(directory=str(templates_dir)), name="static")


@app.on_event("startup")
async def startup_event():
    """Initialize database and start victim_app on startup."""
    init_db()  # init_db already calls seed_past_incidents internally
    init_supervisor().start()


@app.on_event("shutdown")
async def shutdown_event():
    """Stop victim_app on shutdown."""
    from tracker.supervisor import get_supervisor
    get_supervisor().stop()


@app.get("/")
async def root():
    """Serve the dashboard HTML."""
    dashboard_path = templates_dir / "dashboard.html"
    if dashboard_path.exists():
        return FileResponse(str(dashboard_path))
    return {"message": "Bug-SOAR Tracker API", "docs": "/docs"}


@app.get("/health")
async def health():
    from tracker.supervisor import get_supervisor
    supervisor = get_supervisor()
    running = supervisor.is_running()
    return {
        "status": "ok" if running else "degraded",
        "victim_app_running": running
    }


if __name__ == "__main__":
    uvicorn.run("tracker.main:app", host="0.0.0.0", port=8000, reload=False)