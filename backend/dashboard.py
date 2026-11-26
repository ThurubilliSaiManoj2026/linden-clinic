"""Serve the compiled reception dashboard on the voice server's origin."""

from pathlib import Path

from backend.voice.server import create_app as create_voice_app
from fastapi import FastAPI
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


class DashboardAssets(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        suffix = Path(path).suffix
        # Explicit media types avoid relying on file associations in the Windows registry.
        types = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}
        if response.status_code in (200, 304) and suffix in types:
            response.headers["Content-Type"] = types[suffix]
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response


def mount_dashboard(app: FastAPI) -> FastAPI:
    index = DIST / "index.html"
    if not index.is_file() or not (DIST / "assets").is_dir():
        raise RuntimeError("Build the dashboard in frontend with npm ci and npm run build.")
    # Only compiled resources are public. Voice signaling and SSE keep their existing origin.
    app.mount("/assets", DashboardAssets(directory=DIST / "assets"), name="dashboard-assets")

    @app.get("/", include_in_schema=False)
    async def reception() -> FileResponse:
        return FileResponse(
            index,
            headers={
                "Cache-Control": "no-cache",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self' blob:; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            },
        )

    return app


def create_app() -> FastAPI:
    return mount_dashboard(create_voice_app())
