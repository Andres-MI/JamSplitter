"""``python -m backend.api [--port N] [--lan] [--data-dir RUTA]``: arranca el servidor."""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import socket
import sys

from backend import config


def _lan_address() -> str | None:
    """Dirección local probable (no envía tráfico: un UDP «connect» solo elige la interfaz)."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    return None


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(
        prog="python -m backend.api", description="Arranca el servidor de JamSplitter."
    )
    parser.add_argument("--port", type=int, help="Puerto (por defecto el de settings.json, 8765)")
    parser.add_argument("--lan", action="store_true", help="Permitir acceso desde la red local")
    parser.add_argument(
        "--no-warmup", action="store_true", help="No precalentar el análisis de tempo al arrancar"
    )
    parser.add_argument("--data-dir", help="Carpeta de datos (por defecto, la del usuario)")
    args = parser.parse_args(argv)
    if args.data_dir:
        os.environ[config.DATA_DIR_ENV] = args.data_dir

    settings = config.load_settings()
    if args.port is not None:
        settings.port = args.port
    if args.lan:
        settings.allow_lan = True
    if not 1 <= settings.port <= 65535:
        print("Error: el puerto debe estar entre 1 y 65535.", file=sys.stderr)
        return 2

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((settings.host, settings.port))
        except OSError as exc:
            print(f"Error: no se puede usar el puerto {settings.port}: {exc}", file=sys.stderr)
            return 1

    import uvicorn

    from backend.analysis import DEFAULT_POST_PROCESSES
    from backend.analysis.warmup import start_warm_up

    from .app import create_app

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    app = create_app(settings, post_processes=list(DEFAULT_POST_PROCESSES))
    print(f"JamSplitter en http://127.0.0.1:{settings.port}", flush=True)
    if settings.allow_lan:
        lan = _lan_address()
        if lan:
            print(f"Desde la red local: http://{lan}:{settings.port}", flush=True)
    if not args.no_warmup:
        start_warm_up()  # hilo de fondo: no retrasa el arranque ni la cola
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, workers=1, log_level="warning")
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
