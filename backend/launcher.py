"""Punto de entrada del paquete (PyInstaller): ``JamSplitter`` / ``python -m backend.launcher``.

* Si ya hay una instancia de JamSplitter en el puerto configurado, solo abre el navegador.
* Si no, instala el modelo incluido en el paquete (si falta), arranca el servidor, espera a que
  responda y abre el navegador. Si el puerto lo usa otro programa, elige uno libre.
* ``--smoke-test``: comprobación de extremo a extremo sobre el binario empaquetado (CI).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import logging.handlers
import multiprocessing
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from backend import config

logger = logging.getLogger("jamsplitter.launcher")

LOG_NAME = "jamsplitter.log"
LOG_MAX_BYTES = 1024 * 1024
LOG_BACKUPS = 3
START_TIMEOUT = 120.0
SMOKE_JOB_TIMEOUT = 1500.0


# ------------------------------------------------------------------------------ recursos


def resource_root() -> Path:
    """Carpeta con los datos incluidos: la del paquete PyInstaller, o la raíz del repositorio."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle)
    return Path(__file__).resolve().parents[1]


def bundled_frontend() -> Path:
    return resource_root() / "frontend" / "dist"


def bundled_model() -> Path:
    from backend.separation.model import CHECKPOINT_NAME

    return resource_root() / "models" / CHECKPOINT_NAME


def install_bundled_model() -> bool:
    """Copia el modelo del paquete a ``models_dir()`` si falta. ``True`` si el modelo está listo."""
    from backend.separation import model

    if model.is_model_ready():
        return True
    source = bundled_model()
    if not source.is_file():
        logger.warning("El paquete no incluye el modelo (%s); se descargará al separar.", source)
        return False
    model.install_from(source)
    return True


# ------------------------------------------------------------------------------ registro


def _safe_print(text: str) -> None:
    stream = sys.stdout
    if stream is None:  # app sin consola
        return
    with contextlib.suppress(Exception):
        stream.write(text + "\n")
        stream.flush()


def setup_logging() -> Path:
    """Registro en ``<datos>/logs/jamsplitter.log`` (rotación sencilla) y en stdout."""
    log_dir = config.data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / LOG_NAME
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    file_handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    if sys.stdout is not None:
        with contextlib.suppress(Exception):
            sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
        root.addHandler(console)
    # Una excepción sin capturar también debe quedar en el log (no hay consola en el .app).
    sys.excepthook = lambda t, v, tb: logger.critical("Error fatal", exc_info=(t, v, tb))
    return path


def _close_logging() -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        with contextlib.suppress(Exception):
            handler.close()
        root.removeHandler(handler)


# ------------------------------------------------------------------------------ red


def is_jamsplitter(port: int, timeout: float = 2.0) -> bool:
    """¿Responde una instancia de JamSplitter en ``127.0.0.1:port``?"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/system", timeout=timeout) as r:
            data = json.load(r)
    except (OSError, ValueError, urllib.error.URLError):
        return False
    return isinstance(data, dict) and "model_ready" in data and "version" in data


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return probe.getsockname()[1]


def open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - abrir el navegador es solo una comodidad
        logger.warning("No se pudo abrir el navegador; abre %s a mano.", url)


def _wait_started(server, thread: threading.Thread, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.started:
            return True
        if not thread.is_alive():
            return False
        time.sleep(0.1)
    return False


# ------------------------------------------------------------------------------ arranque


def run(args: argparse.Namespace) -> int:
    settings = config.load_settings()
    if args.port is not None:
        settings.port = args.port
    if is_jamsplitter(settings.port):
        url = f"http://127.0.0.1:{settings.port}"
        logger.info("JamSplitter ya está en marcha en %s; solo se abre el navegador.", url)
        _safe_print(f"JamSplitter ya está abierto en {url}")
        if not args.no_browser:
            open_browser(url)
        return 0
    if not port_is_free(settings.host, settings.port):
        busy = settings.port
        settings.port = free_port(settings.host)
        logger.warning(
            "El puerto %d está ocupado por otro programa; se usa el %d.", busy, settings.port
        )

    install_bundled_model()

    from backend.analysis.warmup import start_warm_up
    from backend.api.server import build_server

    server = build_server(settings, frontend_dist=bundled_frontend(), log_config=None)
    url = f"http://127.0.0.1:{settings.port}"

    def announce() -> None:
        while not server.started and not server.should_exit:
            time.sleep(0.1)
        if server.started:
            logger.info("JamSplitter listo en %s", url)
            _safe_print("")
            _safe_print(f"JamSplitter está funcionando en {url}")
            _safe_print("No cierres esta ventana mientras uses JamSplitter.")
            if not args.no_browser:
                open_browser(url)

    threading.Thread(target=announce, name="announce", daemon=True).start()
    start_warm_up()
    # server.run() en el hilo principal: uvicorn captura SIGINT y SIGTERM (cierre desde el Dock,
    # el sistema o Ctrl+C) y para de forma limpia, igual que ``POST /api/shutdown``.
    server.run()
    logger.info("JamSplitter cerrado.")
    return 0


# ------------------------------------------------------------------------------ smoke test


def synthetic_audio(seconds: float = 4.0, rate: int = 44100) -> bytes:
    """WAV estéreo con acordes y clics: audio mínimo pero con contenido en todas las bandas."""
    import numpy as np
    import soundfile as sf

    t = np.arange(int(seconds * rate)) / rate
    rng = np.random.default_rng(1)
    left = 0.25 * np.sin(2 * np.pi * 110 * t) + 0.2 * np.sin(2 * np.pi * 330 * t)
    right = 0.25 * np.sin(2 * np.pi * 110 * t) + 0.2 * np.sin(2 * np.pi * 440 * t)
    clicks = np.zeros_like(t)
    for beat in np.arange(0, seconds, 0.5):
        i = int(beat * rate)
        clicks[i : i + 800] = (
            rng.normal(0, 0.4, len(clicks[i : i + 800]))
            * np.linspace(1, 0, 800)[: len(clicks[i : i + 800])]
        )
    data = np.stack([left + clicks, right + clicks], axis=1).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, data, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _http(method: str, url: str, body: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _smoke_checks(base: str) -> None:
    status, _, body = _http("GET", f"{base}/api/system")
    _expect(status == 200, f"/api/system respondió {status}")
    system = json.loads(body)
    _expect(system.get("model_ready") is True, "el modelo del paquete no se instaló")
    print(f"  sistema: versión {system['version']}, dispositivo {system['device']}", flush=True)

    status, _, body = _http("GET", f"{base}/")
    _expect(status == 200 and b'<div id="root"' in body, "el frontend incluido no se sirve en /")

    boundary = "----jamsplitter-smoke"
    audio = synthetic_audio()
    payload = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="prueba.wav"\r\nContent-Type: audio/wav\r\n\r\n'
        ).encode()
        + audio
        + f"\r\n--{boundary}--\r\n".encode()
    )
    status, _, body = _http(
        "POST", f"{base}/api/songs", payload,
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )  # fmt: skip
    _expect(status == 201, f"la subida respondió {status}: {body[:200]!r}")
    uploaded = json.loads(body)
    song_id, job_id = uploaded["song"]["id"], uploaded["job"]["id"]

    deadline = time.monotonic() + SMOKE_JOB_TIMEOUT
    last = ""
    while True:
        status, _, body = _http("GET", f"{base}/api/jobs/{job_id}")
        _expect(status == 200, f"/api/jobs respondió {status}")
        job = json.loads(body)
        line = f"{job['status']} {job['stage']} {int(job['fraction'] * 100)}%"
        if line != last:
            print(f"  trabajo: {line}", flush=True)
            last = line
        if job["status"] == "done":
            break
        _expect(job["status"] in ("queued", "running"), f"el trabajo acabó en {job}")
        _expect(time.monotonic() < deadline, "el trabajo no terminó a tiempo")
        time.sleep(1.0)

    status, _, body = _http("GET", f"{base}/api/songs/{song_id}")
    song = json.loads(body)
    _expect(song.get("status") == "ready", f"la canción no quedó lista: {song.get('status')}")
    _expect(len(song.get("stems", [])) == 6, f"se esperaban 6 pistas: {song.get('stems')}")

    _expect(song.get("bpm") is not None, "el análisis de tempo (librosa) no produjo BPM")
    print(f"  tempo detectado: {song['bpm']} BPM", flush=True)

    status, _, body = _http("GET", f"{base}/api/songs/{song_id}/peaks")
    _expect(status == 200, f"peaks respondió {status}")
    peaks = json.loads(body)
    _expect(len(peaks.get("stems", {})) == 6, "los picos no cubren las 6 pistas")

    stem = song["stems"][0]
    status, headers, body = _http(
        "GET", f"{base}/api/songs/{song_id}/stems/{stem}", headers={"Range": "bytes=0-99"}
    )
    _expect(status == 206, f"la pista con Range respondió {status}")
    _expect(len(body) == 100 and body[:4] == b"fLaC", "la pista no es un FLAC válido")
    _expect(headers.get("content-range", "").startswith("bytes 0-99/"), "falta Content-Range")
    print("  6 pistas, picos y descarga con Range correctos", flush=True)


def smoke_test() -> int:
    """Arranca el servidor en un puerto libre con datos temporales y recorre el camino completo."""
    print("JamSplitter: prueba de humo", flush=True)
    with tempfile.TemporaryDirectory(
        prefix="jamsplitter-smoke-", ignore_cleanup_errors=True
    ) as tmp:
        os.environ[config.DATA_DIR_ENV] = tmp
        setup_logging()
        try:
            _expect(install_bundled_model(), "el paquete no incluye el modelo")
            from backend.analysis.warmup import start_warm_up
            from backend.api.server import build_server

            settings = config.Settings(port=free_port())
            server = build_server(settings, frontend_dist=bundled_frontend(), log_config=None)
            thread = threading.Thread(target=server.run, name="smoke-server", daemon=True)
            thread.start()
            _expect(_wait_started(server, thread, START_TIMEOUT), "el servidor no arrancó")
            start_warm_up()
            base = f"http://127.0.0.1:{settings.port}"
            print(f"  servidor en {base}", flush=True)
            _smoke_checks(base)

            status, _, _ = _http("POST", f"{base}/api/shutdown", b"")
            _expect(status == 202, f"/api/shutdown respondió {status}")
            thread.join(30)
            _expect(not thread.is_alive(), "el servidor no se cerró tras /api/shutdown")
        except Exception as exc:
            logger.exception("Prueba de humo fallida")
            print(f"FALLO en la prueba de humo: {type(exc).__name__}: {exc}", flush=True)
            return 1
        finally:
            _close_logging()  # Windows no deja borrar un log abierto
    print("Prueba de humo correcta.", flush=True)
    return 0


# ------------------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(prog="JamSplitter", description="Abre JamSplitter.")
    parser.add_argument("--port", type=int, help="Puerto (por defecto el de settings.json)")
    parser.add_argument("--data-dir", help="Carpeta de datos (por defecto, la del usuario)")
    parser.add_argument("--no-browser", action="store_true", help="No abrir el navegador")
    parser.add_argument(
        "--smoke-test", action="store_true", help="Prueba de extremo a extremo y salir"
    )
    args = parser.parse_args(argv)
    if args.data_dir:
        os.environ[config.DATA_DIR_ENV] = args.data_dir
    if args.smoke_test:
        code = smoke_test()
        sys.stdout and sys.stdout.flush()
        os._exit(code)  # no esperar a hilos de torch/OpenMP
    log_path = setup_logging()
    logger.info("Registro en %s", log_path)
    try:
        return run(args)
    except Exception:
        logger.exception("JamSplitter no pudo arrancar")
        _safe_print(f"JamSplitter no pudo arrancar. Detalles en {log_path}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
