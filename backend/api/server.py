"""Servidor uvicorn controlable: la app (con post-procesos) y un ``uvicorn.Server`` al que
``POST /api/shutdown`` puede pedir que pare de forma limpia."""

from __future__ import annotations

from pathlib import Path

import uvicorn

from backend import config

from .app import create_app


def build_server(
    settings: config.Settings,
    *,
    frontend_dist: str | Path | None = None,
    log_config: dict | None = None,
) -> uvicorn.Server:
    """Servidor listo para ``server.run()`` (hilo principal) o un hilo propio.

    Con ``log_config=None`` uvicorn no toca el logging (necesario sin consola)."""
    from backend.analysis import DEFAULT_POST_PROCESSES

    holder: dict[str, uvicorn.Server] = {}

    def stop() -> None:
        server = holder.get("server")
        if server is not None:
            server.should_exit = True

    app = create_app(
        settings,
        post_processes=list(DEFAULT_POST_PROCESSES),
        frontend_dist=frontend_dist,
        on_shutdown=stop,
    )
    uv_config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        workers=1,
        log_level="warning",
        log_config=log_config,
    )
    holder["server"] = server = uvicorn.Server(uv_config)
    return server
