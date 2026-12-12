from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .core.llm import status as llm_status
from .db import init_db
from .settings import REPO_ROOT, settings

@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(title="AURA", lifespan=lifespan)

# Only pages served from this machine may call the API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[f"http://127.0.0.1:{settings.port}", f"http://localhost:{settings.port}"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    """Reports which brains are configured. Contains no personal data."""
    return {"ok": True, **llm_status()}


# The dashboard is served from this app (same origin), not opened as a file.
app.mount("/", StaticFiles(directory=REPO_ROOT / "frontend", html=True), name="frontend")
