"""CLI: ``python -m backend.separation <archivo> [--device cpu|cuda|mps] [--data-dir RUTA]``."""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import signal
import sys
import threading

from backend import config

_STAGE_ES = {
    "loading_model": "Preparando",
    "separating": "Separando",
    "saving": "Guardando",
    "done": "Listo",
}


def _reconfigure_streams() -> None:
    """Evita UnicodeEncodeError con stdout/stderr redirigidos (p. ej. cp1252 en Windows)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(Exception):
                reconfigure(errors="replace")


class _Progress:
    """Línea de progreso sin secuencias ANSI (la consola clásica de Windows no las admite).

    En una TTY reescribe la misma línea con ``\r`` y la rellena con espacios hasta el largo
    de la anterior. Si no es una TTY, imprime líneas normales solo al cambiar la etapa o
    cada 10 %.
    """

    def __init__(self) -> None:
        self._prev_len = 0
        self._last_key: tuple[str, int] | None = None

    def update(self, text: str, key: tuple[str, int] | None = None) -> None:
        out = sys.stdout
        if out.isatty():
            out.write("\r" + text.ljust(self._prev_len))
            self._prev_len = len(text)
        else:
            if key is not None and key == self._last_key:
                return
            self._last_key = key
            out.write(text + "\n")
        out.flush()

    def end(self) -> None:
        """Termina la línea en curso (solo hace falta en una TTY)."""
        if sys.stdout.isatty() and self._prev_len:
            sys.stdout.write("\n")
            sys.stdout.flush()
        self._prev_len = 0


_progress = _Progress()


def _line(text: str, key: tuple[str, int] | None = None) -> None:
    _progress.update(text, key)


def _analyze(song, steps, cancel) -> str | None:
    """Ejecuta los post-procesos tras separar. Un fallo es un aviso, no un error de la CLI."""
    from backend.library import Library

    _line("Analizando el tempo...", ("analyzing", 0))
    warning = None
    library = Library(song.path.parent)
    for step in steps:
        try:
            step(library, song.id, cancel)
        except Exception as exc:  # noqa: BLE001
            warning = f"no se pudo analizar el tempo: {exc}"
    _progress.end()
    return warning


def main(argv: list[str] | None = None) -> int:
    _reconfigure_streams()
    parser = argparse.ArgumentParser(
        prog="python -m backend.separation",
        description="Separa una canción en pistas (bajo, guitarra, batería, voz, piano, resto).",
    )
    parser.add_argument("archivo", nargs="?", help="Archivo de audio o vídeo a separar")
    parser.add_argument(
        "--download-model",
        action="store_true",
        help="Solo descarga el modelo (si falta) y termina",
    )
    parser.add_argument("--device", choices=["cpu", "cuda", "mps"], help="Forzar dispositivo")
    parser.add_argument("--data-dir", help="Carpeta de datos (por defecto, la del usuario)")
    args = parser.parse_args(argv)
    if not args.archivo and not args.download_model:
        parser.error("indica un archivo a separar o usa --download-model")

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    if args.data_dir:
        os.environ[config.DATA_DIR_ENV] = args.data_dir

    # Se importa tras fijar el entorno; torch/demucs son lentos de cargar.
    from backend.analysis import DEFAULT_POST_PROCESSES

    from . import model
    from .engine import AudioReadError, SeparationCancelled, separate

    cancel = threading.Event()

    def on_sigint(signum, frame):
        if cancel.is_set():
            raise KeyboardInterrupt
        cancel.set()
        _line("Cancelando... (pulsa Ctrl+C otra vez para forzar)", ("cancel", 0))

    signal.signal(signal.SIGINT, on_sigint)

    try:
        if not model.is_model_ready():
            print("Primera vez: descargando el modelo de separación (~55 MB).")

            def on_download(done: int, total: int) -> None:
                if cancel.is_set():
                    raise KeyboardInterrupt
                mb = done / 1e6
                _line(f"Descargando modelo: {mb:.1f}/{total / 1e6:.1f} MB" if total
                      else f"Descargando modelo: {mb:.1f} MB",
                      ("download", int(done / total * 10) if total else int(mb // 10)))  # fmt: skip

            model.ensure_model(on_download)
            _progress.end()

        if args.download_model:
            print(f"Modelo listo: {model.checkpoint_path()}")
            return 0

        def on_progress(stage: str, fraction: float, message: str) -> None:
            _line(f"{_STAGE_ES.get(stage, stage)}: {fraction * 100:5.1f} %  {message}",
                  (stage, int(fraction * 10)))  # fmt: skip

        result = separate(args.archivo, device=args.device, on_progress=on_progress,
                          cancel_event=cancel)  # fmt: skip
        _progress.end()
        analysis_warning = _analyze(result, DEFAULT_POST_PROCESSES, cancel)
    except (SeparationCancelled, KeyboardInterrupt):
        _progress.end()
        print("Cancelado.")
        return 130
    except model.ModelNotAvailableError as exc:
        _progress.end()
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except (FileNotFoundError, AudioReadError) as exc:
        _progress.end()
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        _progress.end()
        print(f"Error inesperado al separar: {exc}", file=sys.stderr)
        return 1

    _progress.end()
    from backend.library import Library

    meta = Library(result.path.parent).get_song(result.id).meta
    print(f"Canción separada: {meta['title']}")
    print(f"  Carpeta:     {result.path}")
    print(f"  Pistas:      {', '.join(meta['stems'])}")
    print(f"  Duración:    {meta['duration_seconds']:.1f} s")
    device = meta["device"]
    if meta["fallback_from"]:
        device += f" (falló {meta['fallback_from']}, se usó cpu)"
    print(f"  Dispositivo: {device}")
    print(f"  Tiempo:      {meta['elapsed_seconds']:.1f} s")
    if meta.get("bpm"):
        print(f"  Tempo:       {meta['bpm']} BPM (primer pulso en {meta['first_beat_seconds']} s)")
    if analysis_warning:
        print(f"  Aviso: {analysis_warning}")
    if meta["clipped_stems"]:
        print(f"  Aviso: se recortó el volumen de: {', '.join(meta['clipped_stems'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
