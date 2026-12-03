"""FastAPI application."""

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse

from sentinel.api import routes_approvals, routes_cases
from sentinel.api.runtime import Runtime
from sentinel.settings import Settings, load_settings
from sentinel.transport import McpStdioTransport

DASHBOARD = Path(__file__).parent / "templates" / "dashboard.html"


def create_app(settings: Settings | None = None, transport_factory=McpStdioTransport,
               base_dir: Path | None = None) -> FastAPI:
    settings = settings or load_settings()
    runtime = Runtime(settings, transport_factory, base_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="Ticket Surge Sentinel", lifespan=lifespan)
    app.state.runtime = runtime
    # Local demo only: refuse other host names (DNS rebinding).
    hosts = ["localhost", "127.0.0.1", "testserver", urlparse(settings.base_url).hostname or ""]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[h for h in hosts if h])
    app.include_router(routes_cases.router)
    app.include_router(routes_approvals.router)

    @app.get("/")
    async def root():
        return RedirectResponse("/incidents")

    @app.get("/incidents")
    async def incidents():
        return HTMLResponse(DASHBOARD.read_text(encoding="utf-8"))

    return app
