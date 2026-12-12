"""Request guards for a local-only API.

Binding to 127.0.0.1 keeps other machines out, but a web page open in your
browser can still try to call localhost (CSRF) or trick DNS into pointing at it
(DNS rebinding). Two checks close both:
  * Host header must be our own loopback name
  * state-changing requests carrying an Origin header must come from our own pages
"""
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .settings import settings

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def guard(request, call_next):
        host = request.headers.get("host", "").rsplit(":", 1)[0].strip("[]")
        if host not in settings.allowed_hosts:
            return JSONResponse({"detail": "bad host"}, status_code=403)
        origin = request.headers.get("origin")
        if request.method in UNSAFE and origin is not None and origin not in settings.allowed_origins:
            return JSONResponse({"detail": "cross-site request blocked"}, status_code=403)
        return await call_next(request)
