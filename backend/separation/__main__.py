"""CLI: ``python -m backend.separation <archivo> [--device cpu|cuda|mps] [--data-dir RUTA]``."""

from __future__ import annotations

import argparse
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


def _line(text: str) -> None:
    sys.stdout.write("\r\x1b[K" + text)
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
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
    from . import model
    from .engine import AudioReadError, SeparationCancelled, separate

    cancel = threading.Event()

    def on_sigint(signum, frame):
        if cancel.is_set():
            raise KeyboardInterrupt
        cancel.set()
        _line("Cancelando… (pulsa Ctrl+C otra vez para forzar)")

    signal.signal(signal.SIGINT, on_sigint)

    try:
        if not model.is_model_ready():
            print("Primera vez: descargando el modelo de separación (≈ 55 MB).")

            def on_download(done: int, total: int) -> None:
                if cancel.is_set():
                    raise KeyboardInterrupt
                mb = done / 1e6
                _line(f"Descargando modelo: {mb:.1f}/{total / 1e6:.1f} MB" if total
                      else f"Descargando modelo: {mb:.1f} MB")  # fmt: skip

            model.ensure_model(on_download)
            print()

        if args.download_model:
            print(f"Modelo listo: {model.checkpoint_path()}")
            return 0

        def on_progress(stage: str, fraction: float, message: str) -> None:
            _line(f"{_STAGE_ES.get(stage, stage)}: {fraction * 100:5.1f} %  {message}")

        result = separate(args.archivo, device=args.device, on_progress=on_progress,
                          cancel_event=cancel)  # fmt: skip
    except (SeparationCancelled, KeyboardInterrupt):
        print("\nCancelado.")
        return 130
    except model.ModelNotAvailableError as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 2
    except (FileNotFoundError, AudioReadError) as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"\nError inesperado al separar: {exc}", file=sys.stderr)
        return 1

    meta = result.meta
    print(f"\nCanción separada: {meta['title']}")
    print(f"  Carpeta:     {result.path}")
    print(f"  Pistas:      {', '.join(meta['stems'])}")
    print(f"  Duración:    {meta['duration_seconds']:.1f} s")
    device = meta["device"]
    if meta["fallback_from"]:
        device += f" (falló {meta['fallback_from']}, se usó cpu)"
    print(f"  Dispositivo: {device}")
    print(f"  Tiempo:      {meta['elapsed_seconds']:.1f} s")
    if meta["clipped_stems"]:
        print(f"  Aviso: se recortó el volumen de: {', '.join(meta['clipped_stems'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
