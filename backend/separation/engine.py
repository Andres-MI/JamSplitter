"""Motor de separación: audio de entrada -> 6 pistas FLAC + meta.json en la biblioteca.

Progreso de la separación
-------------------------
``demucs.apply.apply_model(split=True, progress=True)`` recorre los segmentos con
``tqdm.tqdm(futures)`` (módulo ``tqdm`` importado en ``demucs.apply``) y calcula cada segmento
de forma perezosa al iterar (``DummyPoolExecutor``). Sustituimos temporalmente ese ``tqdm``
por un envoltorio propio que, en cada paso, comprueba la cancelación y emite el progreso.
Se prefiere a reimplementar el bucle de segmentos (duplicaría la lógica de solapes/pesos de
Demucs) o a inferirlo del tiempo (impreciso). Demucs está fijado en 4.0.1; si una versión
futura no tuviera ese ``tqdm``, se degrada a progreso solo por latido, sin romper.
"""

from __future__ import annotations

import contextlib
import gc
import logging
import os
import subprocess
import tempfile
import threading
import time
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from backend.library import Library, Song, SongNotFound
from backend.library.peaks import build_peaks_document, compute_peaks

from .device import select_device
from .model import MODEL_NAME, load_model

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44100
SHIFTS = 1
OVERLAP = 0.25
HEARTBEAT_SECONDS = 2.0
INTERRUPTED_MESSAGE = "Interrumpida al cerrar la app"

ProgressCallback = Callable[[str, float, str], None]


class SeparationCancelled(Exception):
    """La separación se canceló a petición del usuario (o por el cierre de la app)."""


class AudioReadError(RuntimeError):
    """No se pudo leer o convertir el archivo de audio."""


SongResult = Song  # compatibilidad: id, path y meta


# --------------------------------------------------------------------------- lectura de audio


def _popen_isolation() -> dict[str, Any]:
    """Lanza el hijo en su propio grupo de procesos: no recibe el Ctrl+C de la consola."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
    return {"start_new_session": True}


def _stop_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    with contextlib.suppress(Exception):
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def read_audio(
    path: Path,
    sample_rate: int = SAMPLE_RATE,
    cancel_event: threading.Event | None = None,
) -> np.ndarray:
    """Convierte cualquier entrada a WAV float 44,1 kHz estéreo con ffmpeg y la lee.

    Devuelve un array float32 de forma (2, muestras). ffmpeg corre en su propio grupo de
    procesos (el Ctrl+C de la consola solo llega a Python) y se termina si se cancela.
    Lanza ``SeparationCancelled`` si ``cancel_event`` se activa.
    """
    import imageio_ffmpeg

    def cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory(prefix="jamsplitter_") as tmp:
        wav = Path(tmp) / "input.wav"
        err_file = Path(tmp) / "stderr.txt"
        cmd = [
            ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(path),
            "-vn", "-ac", "2", "-ar", str(sample_rate), "-c:a", "pcm_f32le", "-f", "wav",
            str(wav),
        ]  # fmt: skip
        try:
            with open(err_file, "wb") as err:
                proc = subprocess.Popen(
                    cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                    **_popen_isolation(),
                )  # fmt: skip
                try:
                    while True:
                        try:
                            proc.wait(timeout=0.1)
                            break
                        except subprocess.TimeoutExpired:
                            if cancelled():
                                raise SeparationCancelled("Separación cancelada.") from None
                finally:
                    _stop_process(proc)
        except OSError as exc:
            raise AudioReadError(f"No se pudo ejecutar ffmpeg: {exc}") from exc
        if cancelled():
            raise SeparationCancelled("Separación cancelada.")
        if proc.returncode != 0 or not wav.is_file():
            text = (
                err_file.read_text(encoding="utf-8", errors="replace") if err_file.exists() else ""
            )
            detail = text.strip().splitlines()
            raise AudioReadError(
                f"No se pudo leer el audio de «{Path(path).name}»"
                + (f": {detail[-1]}" if detail else ".")
            )
        data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
    if sr != sample_rate or data.shape[0] == 0:
        raise AudioReadError(f"El archivo «{Path(path).name}» no contiene audio utilizable.")
    return np.ascontiguousarray(data.T)


# --------------------------------------------------------------------------- progreso


class _Reporter:
    """Emite progreso, comprueba cancelación y re-emite el último valor (latido)."""

    def __init__(self, callback: ProgressCallback | None, cancel_event: threading.Event | None):
        self._callback = callback
        self._cancel = cancel_event
        self._lock = threading.Lock()
        self._last: tuple[str, float, str] = ("loading_model", 0.0, "")
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    def check_cancel(self) -> None:
        if self._cancel is not None and self._cancel.is_set():
            raise SeparationCancelled("Separación cancelada.")

    def emit(self, stage: str, fraction: float, message: str) -> None:
        self.check_cancel()
        fraction = min(1.0, max(0.0, float(fraction)))
        with self._lock:
            self._last = (stage, fraction, message)
            if self._callback:
                self._callback(stage, fraction, message)

    def _beat(self, stop: threading.Event) -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            with self._lock:
                if stop.is_set() or not self._callback:
                    return
                try:
                    self._callback(*self._last)
                except Exception:
                    logger.exception("Error en el callback de progreso (latido)")

    @contextlib.contextmanager
    def heartbeat(self) -> Iterator[None]:
        stop = threading.Event()
        thread = threading.Thread(target=self._beat, args=(stop,), name="heartbeat", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=5)


_patch_lock = threading.Lock()


@contextlib.contextmanager
def _demucs_progress(step: Callable[[float], None], passes: int) -> Iterator[None]:
    """Sustituye ``demucs.apply.tqdm`` por un envoltorio que llama a ``step(fracción)``."""
    import demucs.apply as demucs_apply

    if not hasattr(demucs_apply, "tqdm"):
        logger.warning("demucs.apply no usa tqdm; el progreso será solo por latido.")
        yield
        return

    counter = {"pass": 0}

    def wrapper(iterable, *args, **kwargs):
        items = list(iterable)
        total = max(len(items), 1)
        index = counter["pass"]
        counter["pass"] += 1
        for i, item in enumerate(items):
            step((index + i / total) / passes)  # comprueba cancelación antes de calcular
            yield item
        step((index + 1) / passes)

    # Este lock se mantiene durante toda la inferencia a propósito: el parche de
    # demucs.apply.tqdm es global al proceso, así que solo puede haber una separación a la
    # vez. La fase 2 usa una cola de un trabajo a la vez, por lo que no hay contención.
    with _patch_lock:
        original = demucs_apply.tqdm
        demucs_apply.tqdm = types.SimpleNamespace(tqdm=wrapper)
        try:
            yield
        finally:
            demucs_apply.tqdm = original


# --------------------------------------------------------------------------- separación


def _run_model(model, wav: np.ndarray, device: str, reporter: _Reporter) -> np.ndarray:
    """Normaliza, separa y des-normaliza. Devuelve (fuentes, canales, muestras) float32."""
    import torch
    from demucs.apply import apply_model

    ref = wav.mean(axis=0)
    mean = float(ref.mean())
    std = max(float(ref.std()), 1e-8)
    mix = torch.from_numpy(((wav - mean) / std).astype(np.float32))[None]

    def step(fraction: float) -> None:
        reporter.emit("separating", fraction, "Separando pistas")

    reporter.emit("separating", 0.0, "Separando pistas")
    with _demucs_progress(step, SHIFTS), torch.no_grad():
        out = apply_model(
            model, mix, shifts=SHIFTS, split=True, overlap=OVERLAP, progress=True, device=device
        )
    sources = out[0].detach().cpu().numpy().astype(np.float32)
    return sources * std + mean


def _empty_cache() -> None:
    """Vacía la caché de la GPU si existe (CUDA o MPS); compatible con torch 2.2."""
    with contextlib.suppress(Exception):
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        mps = getattr(torch, "mps", None)
        if mps is not None and hasattr(mps, "empty_cache"):
            with contextlib.suppress(Exception):
                mps.empty_cache()


def _release_gpu(model) -> None:
    with contextlib.suppress(Exception):
        model.to("cpu")
    gc.collect()
    _empty_cache()


def separate_song(
    song_id: str,
    *,
    device: str | None = None,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    library_dir: str | os.PathLike[str] | None = None,
) -> Song:
    """Separa una canción ya creada en la biblioteca (``pending`` o ``error``).

    Estados: ``processing`` mientras trabaja, ``ready`` al terminar (pistas FLAC + ``peaks.json``)
    o ``error`` (con ``meta["error"]``) si falla. Si se cancela, la canción se borra entera.
    ``on_progress(stage, fraction, message)`` con stage en ``loading_model``, ``separating``,
    ``saving`` y ``done``; puede llamarse desde otro hilo (latido cada ~2 s al separar).
    """
    library = Library(library_dir)
    song = library.get_song(song_id)
    original = library.original_path(song)
    if not original.is_file():
        raise FileNotFoundError(f"Falta el archivo original de la canción {song_id}.")
    device = device or select_device()
    reporter = _Reporter(on_progress, cancel_event)
    started = time.monotonic()
    clipped: list[str] = []
    fallback_from: str | None = None
    used_device = device

    try:
        reporter.check_cancel()
        library.reset_outputs(song_id)
        library.set_status(
            song_id, "processing", sample_rate=SAMPLE_RATE, model=MODEL_NAME, device=device,
            fallback_from=None, stems=[], clipped_stems=[], elapsed_seconds=None,
        )  # fmt: skip
        reporter.emit("loading_model", 0.0, "Leyendo el audio")
        wav = read_audio(original, cancel_event=cancel_event)
        duration = round(wav.shape[1] / SAMPLE_RATE, 3)
        library.update_meta(song_id, {"duration_seconds": duration})
        reporter.emit("loading_model", 0.3, "Cargando el modelo")
        model = load_model()
        reporter.emit("loading_model", 1.0, "Modelo cargado")

        with reporter.heartbeat():
            failure: str | None = None
            try:
                sources = _run_model(model, wav, device, reporter)
            except SeparationCancelled:
                raise
            except Exception as exc:
                if device == "cpu":
                    raise
                failure = str(exc) or exc.__class__.__name__  # solo el texto, no la excepción
            if failure is not None:
                # Fuera del except: así la excepción (y sus tensores) ya no están referenciados
                # cuando se vacía la caché de la GPU.
                logger.warning(
                    "Falló la separación en %s (%s); se reintenta en cpu.", device, failure
                )
                _release_gpu(model)
                fallback_from, used_device = device, "cpu"
                reporter.emit("separating", 0.0, f"Fallo en {device}; reintentando en CPU")
                sources = _run_model(model, wav, "cpu", reporter)

        if used_device in ("cuda", "mps"):
            _release_gpu(model)  # libera la caché también tras una separación correcta
        names = list(model.sources)
        stems_dir = library.stems_dir(song_id)
        stems_dir.mkdir(parents=True, exist_ok=True)
        peaks: dict[str, list[float]] = {}
        for i, name in enumerate(names):
            reporter.emit("saving", i / len(names), f"Guardando {name}")
            data = sources[i].T  # (muestras, canales)
            if float(np.max(np.abs(data))) > 1.0:
                logger.warning("La pista %s superaba [-1, 1]; se recorta.", name)
                clipped.append(name)
                data = np.clip(data, -1.0, 1.0)
            sf.write(str(stems_dir / f"{name}.flac"), data, SAMPLE_RATE, subtype="PCM_24")
            peaks[name] = compute_peaks(data, SAMPLE_RATE)
        reporter.emit("saving", 0.98, "Guardando metadatos")
        library.write_peaks(song_id, build_peaks_document(peaks, duration))
        reporter.check_cancel()
        song = library.set_status(
            song_id, "ready", stems=names, clipped_stems=clipped, device=used_device,
            fallback_from=fallback_from, elapsed_seconds=round(time.monotonic() - started, 2),
        )  # fmt: skip
        reporter.emit("done", 1.0, "Listo")
        return song

    except (SeparationCancelled, KeyboardInterrupt):
        with contextlib.suppress(SongNotFound):
            if getattr(cancel_event, "interrupted", False):
                # Cierre de la app, no cancelación del usuario: se conserva (reintentable).
                with contextlib.suppress(Exception):
                    library.reset_outputs(song_id)
                    library.set_status(song_id, "error", error=INTERRUPTED_MESSAGE, stems=[])
            else:
                library.delete_song(song_id)
        raise
    except SongNotFound:
        raise  # la borraron mientras se separaba: no hay nada que conservar
    except BaseException as exc:
        # Error real: se conserva la carpeta con status "error" para poder mostrarlo.
        with contextlib.suppress(Exception):
            library.reset_outputs(song_id)
            library.set_status(
                song_id, "error", error=str(exc) or exc.__class__.__name__, stems=[],
                device=used_device, fallback_from=fallback_from,
                elapsed_seconds=round(time.monotonic() - started, 2),
            )  # fmt: skip
        raise


def separate(
    input_path: str | os.PathLike[str],
    *,
    device: str | None = None,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    library_dir: str | os.PathLike[str] | None = None,
) -> Song:
    """Crea la canción en la biblioteca a partir de ``input_path`` y la separa (uso de la CLI)."""
    source = Path(input_path)
    if not source.is_file():
        raise FileNotFoundError(f"No existe el archivo: {source}")
    library = Library(library_dir)
    song = library.create_song(source, source.name)
    return separate_song(
        song.id,
        device=device,
        on_progress=on_progress,
        cancel_event=cancel_event,
        library_dir=library.root,
    )
