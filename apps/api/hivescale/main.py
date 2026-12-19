from datetime import timedelta

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .config import get_settings
from .db import new_session, utcnow
from .models import WorkerHeartbeat
from .routers import auth, devices, farm, people

CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; "
       "base-uri 'none'; frame-ancestors 'none'")


# What a phone asks for when the dashboard is added to its home screen.
APP_FILES = {"manifest.webmanifest", "icon-192.png", "icon-512.png", "apple-touch-icon.png"}


def create_app() -> FastAPI:
    s = get_settings().require("api")
    app = FastAPI(title="HiveScale", version="0.1.0", docs_url=None if s.production else "/api/docs",
                  openapi_url=None if s.production else "/api/openapi.json", redoc_url=None)

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        h, api = response.headers, request.url.path.startswith("/api")
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "same-origin"
        h["Permissions-Policy"] = "geolocation=(self), camera=(self)"
        if api:
            h["Cache-Control"] = "no-store"
        else:
            h["Content-Security-Policy"] = CSP
        if s.production:
            h["Strict-Transport-Security"] = "max-age=31536000"
        return response

    for module in (auth, farm, people, devices):
        app.include_router(module.router)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/readyz")
    def readyz(response: Response):
        """Ready needs the database. Worker state is reported so monitoring can alarm on it separately."""
        try:
            with new_session() as db:
                db.execute(text("select 1"))
                beat = db.get(WorkerHeartbeat, "worker")
        except Exception:
            response.status_code = 503
            return {"database": False}
        fresh = bool(beat and utcnow() - beat.at < timedelta(seconds=60))
        return {
            "database": True,
            "worker": fresh,
            "mqtt": fresh and beat.mqtt_connected,
            "worker_detail": beat.detail if beat else None,
        }

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
    def unknown(rest: str):
        return JSONResponse({"detail": "Not found"}, 404)

    if (s.web_dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=s.web_dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path in APP_FILES:
                return FileResponse(s.web_dist / path)
            return FileResponse(s.web_dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
