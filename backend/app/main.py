from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import security
from .api import router as api_router
from .core.llm import status as llm_status
from .db import init_db
from .services import phone, scheduler
from .settings import REPO_ROOT, settings


@asynccontextmanager
async def lifespan(_app):
    init_db()
    scheduler.start()
    phone.start()
    yield
    scheduler.stop()
    phone.stop()


app = FastAPI(title="AURA", lifespan=lifespan)

# Only pages served from this machine may call the API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(settings.allowed_origins),
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["content-type"],
)
security.install(app)
app.include_router(api_router)


@app.get("/health")
def health():
    """Reports which brains are configured. Contains no personal data."""
    return {"ok": True, **llm_status(), "web_lookups": settings.web_lookups_enabled}


# The dashboard is served from this app (same origin), not opened as a file.
app.mount("/", StaticFiles(directory=REPO_ROOT / "frontend", html=True), name="frontend")
